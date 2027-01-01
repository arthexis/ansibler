"""Installed Django adapter in a private standalone SQLite fixture; no real applications."""

import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
MODULE = "ansibler.gway.django_migrate"
SNAPSHOT = "ansibler.gway.sqlite_snapshot"

INITIAL = """from django.db import migrations, models
class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [migrations.CreateModel(name="Item", fields=[
        ("id", models.AutoField(primary_key=True)),
        ("value", models.IntegerField(default=0)),
    ])]
"""
NEXT = """from django.db import migrations, models
class Migration(migrations.Migration):
    dependencies = [("sample", "0001_initial")]
    operations = [migrations.AddField(model_name="item", name="label",
                                    field=models.CharField(max_length=30, default="kept"))]
"""
FAILURE = """from django.db import migrations
def stop(apps, schema_editor):
    raise RuntimeError("private-sentinel")
class Migration(migrations.Migration):
    dependencies = [("sample", "0002_label")]
    operations = [migrations.RunPython(stop)]
"""


class DjangoMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.app = self.project / "sample"
        self.app.mkdir()
        self.migrations = self.app / "migrations"
        self.migrations.mkdir()
        (self.app / "__init__.py").touch()
        (self.migrations / "__init__.py").touch()
        (self.migrations / "0001_initial.py").write_text(INITIAL)
        self.database = self.root / "db.sqlite3"
        self.backup = self.root / "backup.sqlite3"
        self.lock = self.root / "migration.lock"
        self.lock.touch(mode=0o600)
        (self.project / "lab_settings.py").write_text(
            "SECRET_KEY='fixture'\nINSTALLED_APPS=['sample']\n"
            "DEFAULT_AUTO_FIELD='django.db.models.AutoField'\nDATABASES={'default': "
            "{'ENGINE':'django.db.backends.sqlite3','NAME':" + repr(str(self.database)) + "}}\n"
        )
        # Initialize the fixture with Django itself, before introducing the upgrade.
        self.command(
            sys.executable,
            "-m",
            "django",
            "migrate",
            "--settings=lab_settings",
            "--noinput",
            cwd=self.project,
        )
        self.database.chmod(0o600)
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("INSERT INTO sample_item(value) VALUES (42)")
            db.commit()
        (self.migrations / "0002_label.py").write_text(NEXT)
        self.params: dict[str, Any] = {
            "resource": "sample_store",
            "project_root": str(self.project),
            "settings_module": "lab_settings",
            "database": str(self.database),
            "lock": str(self.lock),
            "operation": "plan",
        }
        self.command("ansible-galaxy", "collection", "build", str(ROOT / "extensions/gway"))
        self.command(
            "ansible-galaxy",
            "collection",
            "install",
            "ansibler-gway-0.3.0.tar.gz",
            "--offline",
            "-p",
            str(self.root),
        )
        self.command("ansible-doc", "-j", MODULE, SNAPSHOT)

    def command(self, *args: str, cwd: Path | None = None, status: int = 0) -> str:
        proc = subprocess.run(
            args,
            cwd=cwd or self.root,
            timeout=60,
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "ANSIBLE_COLLECTIONS_PATH": str(self.root),
                "ANSIBLE_HOME": str(self.root / "ansible-home"),
                "ANSIBLE_LOCAL_TEMP": str(self.root / "ansible-tmp"),
                "ANSIBLE_REMOTE_TEMP": str(self.root / "ansible-remote"),
                "ANSIBLE_NOCOLOR": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )
        log = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, status, log[-2500:])
        self.assertNotIn("private-sentinel", log)
        return proc.stdout

    def play(
        self,
        params: dict[str, Any] | None = None,
        *,
        check: bool = False,
        status: int = 0,
        module: str = MODULE,
    ) -> dict[str, Any]:
        path = self.root / "play.json"
        output = self.root / "result.json"
        output.unlink(missing_ok=True)
        path.write_text(
            json.dumps(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "vars": {"ansible_python_interpreter": sys.executable},
                        "tasks": [
                            {
                                module: params or self.params,
                                "register": "out",
                                "ignore_errors": True,
                                "no_log": True,
                            },
                            {
                                "ansible.builtin.copy": {
                                    "content": "{{ out | to_json }}",
                                    "dest": str(output),
                                    "mode": "0600",
                                },
                                "check_mode": False,
                                "no_log": True,
                            },
                        ],
                    }
                ]
            )
        )
        args = ["ansible-playbook", "-i", "localhost,", str(path)]
        if check:
            args.append("--check")
        self.command(*args)
        result: dict[str, Any] = json.loads(output.read_text())
        self.assertEqual(bool(result.get("failed")), status != 0, result.get("state"))
        return result

    def pin(self) -> dict[str, Any]:
        planned = self.play()
        return {
            **self.params,
            "operation": "migrate",
            "expected_plan_sha256": planned["plan_sha256"],
            "expected_database_sha256": planned["database_sha256"],
            "backup": str(self.backup),
        }

    def test_native_snapshot_and_migration(self) -> None:
        before = self.database.read_bytes()
        apply = self.pin()
        params = {
            "resource": self.params["resource"],
            "database": str(self.database),
            "backup": str(self.backup),
            "lock": str(self.lock),
            "expected_database_sha256": apply["expected_database_sha256"],
            "operation": "backup",
        }

        def snapshot(**changes: Any) -> dict[str, Any]:
            check = changes.pop("check", False)
            status = changes.pop("status", 0)
            return self.play({**params, **changes}, module=SNAPSHOT, check=check, status=status)

        self.assertFalse(snapshot(operation="plan")["changed"])
        self.assertTrue(snapshot(check=True)["changed"])
        self.assertFalse(self.backup.exists())
        self.assertEqual(snapshot(operation="verify", status=1)["state"], "blocked")
        self.assertEqual(
            snapshot(expected_database_sha256="0" * 64, status=1)["state"], "blocked"
        )
        with self.lock.open("rb") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(snapshot(status=1)["state"], "blocked")
        sidecar = Path(str(self.database) + "-wal")
        sidecar.touch(mode=0o600)
        self.assertEqual(snapshot(status=1)["state"], "blocked")
        sidecar.unlink()
        self.assertFalse(self.backup.exists())
        self.backup.write_bytes(b"partial")
        self.backup.chmod(0o600)
        self.assertEqual(snapshot(status=1)["state"], "blocked")
        self.assertEqual(self.backup.read_bytes(), b"partial")
        self.backup.unlink()
        result = snapshot()
        self.assertTrue(result["changed"])
        self.assertEqual(result["backup_sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(self.backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.backup.read_bytes(), before)
        self.assertFalse(snapshot()["changed"])
        self.assertEqual(self.play(apply)["state"], "migrated")
        self.assertNotEqual(self.database.read_bytes(), before)
        self.assertEqual(snapshot(operation="verify")["state"], "backup_verified")
        self.assertEqual(snapshot(status=1)["state"], "blocked")
        self.assertEqual(self.backup.read_bytes(), before)

    def test_real_plan_upgrade_idempotence_and_uncertain_failure(self) -> None:
        before = self.database.read_bytes()
        planned = self.play()
        self.assertEqual(planned["state"], "pending")
        self.assertEqual(planned["pending"], 1)
        self.assertFalse(planned["changed"])
        self.assertEqual(planned["database_sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(self.database.read_bytes(), before)
        apply = self.pin()
        with self.lock.open("rb") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.play(status=1)["state"], "blocked")
        for bad in (
            {**apply, "expected_plan_sha256": "0" * 64},
            {**apply, "expected_database_sha256": "0" * 64},
            apply,
            {**apply, "database": str(self.root / "missing.sqlite")},
        ):
            self.assertEqual(self.play(bad, status=1)["state"], "blocked")
            self.assertEqual(self.database.read_bytes(), before)
        self.assertTrue(self.play(apply, check=True)["changed"])
        self.assertEqual(self.database.read_bytes(), before)
        sidecar = Path(str(self.database) + "-wal")
        sidecar.touch(mode=0o600)
        self.assertEqual(self.play(status=1)["state"], "blocked")
        sidecar.unlink()
        shutil.copy2(self.database, self.backup)
        self.backup.chmod(0o600)
        with closing(sqlite3.connect(self.backup)) as stale:
            stale.execute("UPDATE sample_item SET value=99")
            stale.commit()
        self.assertEqual(self.play(apply, status=1)["state"], "blocked")
        self.assertEqual(self.database.read_bytes(), before)
        shutil.copy2(self.database, self.backup)
        result = self.play(apply)
        self.assertEqual(result["state"], "migrated")
        self.assertTrue(result["changed"])
        self.assertEqual(result["pending"], 0)
        self.assertEqual(self.backup.read_bytes(), before)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(
                db.execute("SELECT value,label FROM sample_item").fetchall(), [(42, "kept")]
            )
        after = self.database.read_bytes()
        self.assertEqual(self.play({**self.params, "operation": "verify"})["pending"], 0)
        self.assertFalse(self.play(self.pin())["changed"])
        self.assertEqual(self.database.read_bytes(), after)

        (self.migrations / "0003_failure.py").write_text(FAILURE)
        shutil.copy2(self.database, self.backup)
        uncertain = self.play(self.pin(), status=1)
        self.assertEqual(uncertain["state"], "uncertain")
        self.assertTrue(uncertain["changed"])
        self.assertEqual(self.play()["pending"], 1)
        self.assertEqual(
            self.play({**self.params, "operation": "verify"}, status=1)["state"], "blocked"
        )
        self.assertEqual(self.backup.read_bytes(), after)


if __name__ == "__main__":
    unittest.main()
