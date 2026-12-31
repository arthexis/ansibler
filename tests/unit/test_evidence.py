"""Exercise both installed entry points using ephemeral signing keys."""

import json
import os
import secrets
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

OLD = "a" * 64
NEW = "b" * 64


class Evidence(unittest.TestCase):
    def setUp(self) -> None:
        cli = shutil.which("ansibler")
        assert cli
        self.authority = Ed25519PrivateKey.generate()
        self.observer = Ed25519PrivateKey.generate()
        self.context = dict(attempt=secrets.token_hex(16), manifest=secrets.token_hex(32))
        self.challenge = secrets.token_hex(32)
        self.inputs = dict(
            cli=cli,
            **self.context,
            requested=NEW,
            challenge=self.challenge,
            authority_key=self.authority.public_key().public_bytes_raw().hex(),
            observer_key=self.observer.public_key().public_bytes_raw().hex(),
        )

    def signed(self, kind: str, fields: dict[str, Any]) -> dict[str, Any]:
        key = self.authority if kind == "admission" else self.observer
        payload = {**self.context, **fields}
        message = f"ansibler-v1/{kind}\0" + json.dumps(
            payload, separators=(",", ":"), sort_keys=True
        )
        return dict(payload=payload, signature=key.sign(message.encode()).hex())

    def bundle(
        self, gate: str = "apply", admitted: str = NEW, **overrides: Any
    ) -> dict[str, Any]:
        fields: dict[str, Any] = dict(
            challenge=self.challenge,
            gate=gate,
            phase="verification",
            installed=NEW,
            active=NEW,
            healthy=True,
            backend_exit=0,
        )
        fields.update(overrides)
        return dict(
            admission=self.signed("admission", dict(admitted=admitted)),
            readback=self.signed("readback", fields),
        )

    def check(
        self, state: str, gate: str = "apply", wire: str | None = None, **changes: Any
    ) -> dict[str, Any]:
        cmd = [self.inputs["cli"], "evidence", gate]
        for name, value in self.inputs.items():
            if name != "cli":
                cmd.extend(["--" + name.replace("_", "-"), value])
        result = subprocess.run(
            cmd,
            input=wire or json.dumps(self.bundle(gate, **changes)),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.stderr, "")
        verdict = json.loads(result.stdout)
        self.assertEqual(verdict["state"], state, verdict)
        ok = state in {"admitted", "verified"}
        self.assertEqual(result.returncode, 0 if ok else 1)
        self.assertIs(verdict["accepted"], ok)
        return dict(verdict)

    def test_plan(self) -> None:
        baseline = dict(phase="admission", backend_exit=None, installed=OLD, active=OLD)
        result = self.check("admitted", "plan", **baseline)
        self.assertEqual(
            [result[k] for k in ("requested", "admitted", "installed", "active")],
            [NEW, NEW, OLD, OLD],
        )
        mismatch = self.check("admission_mismatch", "plan", admitted=OLD, **baseline)
        self.assertEqual(mismatch["active"], OLD)
        self.check("baseline_mismatch", "plan", **{**baseline, "active": NEW})

    def test_backend_rebuilds_old_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            installed = Path(tmp) / "installed"
            active = Path(tmp) / "current"
            active.write_text(OLD)

            def backend() -> int:
                installed.write_text(OLD)
                return 0

            code = backend()
            for gate in ("apply", "status"):
                result = self.check(
                    "revision_mismatch",
                    gate,
                    installed=installed.read_text(),
                    active=active.read_text(),
                    backend_exit=code,
                )
                self.assertEqual(result["active"], OLD)
            self.check("revision_mismatch", active=OLD)
            self.check("revision_mismatch", installed=OLD)

    def test_progress_and_health(self) -> None:
        for phase in ("admission", "staging", "activation"):
            self.check("incomplete", "status", phase=phase)
        self.check("unhealthy", healthy=False)
        self.check("unknown", healthy=None)
        self.check("unknown", active=None)
        self.check("unknown", backend_exit=False)
        self.check("backend_failed", backend_exit=1)
        self.check("verified")
        self.check("verified", "status")

    def test_binding_and_missing_evidence(self) -> None:
        self.check("unknown", challenge="0" * 64)
        self.check("unknown", attempt="0" * 32)
        self.check("unknown", manifest="0" * 64)
        self.check("unknown", wire=json.dumps(self.bundle("plan")))
        forged = self.bundle()
        forged["admission"]["signature"] = "0" * 128
        self.check("unknown", wire=json.dumps(forged))
        bundle = self.bundle()
        bundle["readback"]["payload"]["healthy"] = "private-text"
        self.assertNotIn("private-text", str(self.check("unknown", wire=json.dumps(bundle))))
        bundle["readback"] = None
        self.check("unknown", wire=json.dumps(bundle))
        self.check("unknown", wire='{"readback":null,' + json.dumps(self.bundle())[1:])
        self.check("unknown", wire="x" * 16385)
        self.inputs["authority_key"] = self.inputs["observer_key"]
        self.check("unknown")

    def test_installed_collection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            env = {
                **os.environ,
                "ANSIBLE_COLLECTIONS_PATH": tmp,
                "ANSIBLE_LOCAL_TEMP": str(root / "tmp"),
            }

            def run(*args: str, code: int = 0) -> None:
                result = subprocess.run(
                    args, cwd=root, env=env, capture_output=True, text=True, timeout=45
                )
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertNotIn(self.challenge, result.stdout + result.stderr)

            run("ansible-galaxy", "collection", "build", str(Path("collection").resolve()))
            run(
                "ansible-galaxy",
                "collection",
                "install",
                "./ansibler-lifecycle-0.1.0.tar.gz",
                "--offline",
                "-p",
                tmp,
            )
            play = root / "gate.json"
            for active in (NEW, OLD):
                variables = {"ansibler_" + k: v for k, v in self.inputs.items()}
                variables.update(
                    ansibler_gate="apply",
                    ansibler_bundle=json.dumps(self.bundle(active=active)),
                )
                play.write_text(
                    json.dumps(
                        [
                            dict(
                                hosts="localhost",
                                connection="local",
                                gather_facts=False,
                                roles=["ansibler.lifecycle.revision_gate"],
                                vars=variables,
                            )
                        ]
                    )
                )
                run(
                    "ansible-playbook",
                    "-i",
                    "localhost,",
                    str(play),
                    *(["--check"] if active == OLD else []),
                    code=0 if active == NEW else 2,
                )
