"""A native Django graph in an isolated candidate, with no Ansible CLI."""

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

ROOT = Path(__file__).resolve().parents[2]
MODULES = ROOT / "extensions/gway/plugins/modules"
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


@unittest.skipIf(os.geteuid() == 0, "native app interpreter must be unprivileged")
class CandidateTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "project"
        migrations = self.project / "sample/migrations"
        migrations.mkdir(parents=True)
        (migrations.parent / "__init__.py").touch()
        (migrations / "__init__.py").touch()
        (migrations / "0001_initial.py").write_text(INITIAL)
        self.migrations = migrations
        self.tools = self.root / "tools"
        self.tools.mkdir()
        shutil.copyfile(
            ROOT / "bootstrap/candidate_migration.py", self.tools / "candidate_migration.py"
        )
        for name in ("django_migrate.py", "sqlite_snapshot.py"):
            shutil.copyfile(MODULES / name, self.tools / name)
        self.candidate = self.root / "candidate"
        self.candidate.mkdir(mode=0o700)
        self.db = self.candidate / "db.sqlite3"
        self.settings = self.project / "lab_settings.py"
        self.write_settings(self.db)

    def write_settings(self, db: Path) -> None:
        self.settings.write_text(
            "SECRET_KEY='fixture'\nINSTALLED_APPS=['sample']\n"
            "DEFAULT_AUTO_FIELD='django.db.models.AutoField'\nDATABASES={'default':"
            "{'ENGINE':'django.db.backends.sqlite3','NAME':" + repr(str(db)) + "}}\n"
        )

    def operation(self, op: str, *extra: str, status: int = 0) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(self.tools / "candidate_migration.py"),
                op,
                "--resource",
                "sample_store",
                "--project",
                str(self.project),
                "--settings",
                "lab_settings",
                "--database",
                str(self.db),
                *extra,
            ],
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(proc.returncode, status, proc.stderr)

    def clear_receipts(self) -> None:
        for name in (
            "migration.lock",
            "migration-plan.json",
            "migration-applied.json",
            "migration-verified.json",
            "migration-before.sqlite3",
        ):
            (self.candidate / name).unlink(missing_ok=True)

    def test_fresh_and_upgrade(self) -> None:
        self.operation("plan", "--fresh")
        self.operation("apply")
        self.operation("verify")
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO sample_item(value) VALUES (42)")
            db.commit()
        self.clear_receipts()
        (self.migrations / "0002_label.py").write_text(NEXT)
        before = self.db.read_bytes()
        self.operation("plan")
        self.operation("apply")
        self.operation("verify")
        self.assertEqual((self.candidate / "migration-before.sqlite3").read_bytes(), before)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(
                db.execute("SELECT value,label FROM sample_item").fetchone(), (42, "kept")
            )
        report = json.loads((self.candidate / "migration-verified.json").read_text())
        self.assertEqual(report["pending"], 0)
        self.clear_receipts()
        self.operation("plan")
        self.assertFalse((self.candidate / "migration-before.sqlite3").exists())
        self.operation("apply")
        self.operation("verify")

    def test_wrong_database_settings_refused(self) -> None:
        self.write_settings(self.root / "not-candidate.sqlite3")
        self.operation("plan", "--fresh", status=1)
        self.assertFalse((self.root / "not-candidate.sqlite3").exists())
        self.assertFalse((self.candidate / "migration-plan.json").exists())

    def test_drift_after_plan_refused(self) -> None:
        self.operation("plan", "--fresh")
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE unexpected(value INTEGER)")
            db.commit()
        self.operation("apply", status=1)
        self.assertFalse((self.candidate / "migration-applied.json").exists())
