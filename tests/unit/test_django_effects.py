"""Validate the independently reviewed Django effect descriptor as data."""

import unittest
from pathlib import Path

from ansibler.effects import Condition, Effect, Pin, reviewed


class DjangoEffectTests(unittest.TestCase):
    def test_native_migration_is_a_fenced_store_write(self) -> None:
        descriptor = (
            Path(__file__).resolve().parents[2]
            / "extensions/gway/effects/django_migrate.v1.json"
        ).read_bytes()
        contracts = reviewed(
            Pin(
                "ansibler.gway.django_migrate",
                "0.2.0",
                "a1527f924bdb588cedae4785fce68335cd1e66a9a16bc17650ad6c40429a6004",
            ),
            descriptor,
        )
        plan, migrate, verify = contracts
        self.assertEqual((plan.effect, verify.effect), (Effect.OBSERVE, Effect.OBSERVE))
        self.assertEqual(migrate.effect, Effect.WRITE)
        self.assertEqual(migrate.phases, ("cut",))
        self.assertEqual(migrate.after, ("plan",))
        self.assertEqual(
            set(migrate.requires), {Condition.FENCED, Condition.QUIESCED, Condition.BACKUP}
        )

    def test_snapshot_is_fenced_but_requires_no_previous_backup(self) -> None:
        descriptor = (
            Path(__file__).resolve().parents[2]
            / "extensions/gway/effects/sqlite_snapshot.v1.json"
        ).read_bytes()
        plan, backup, verify = reviewed(
            Pin(
                "ansibler.gway.sqlite_snapshot",
                "0.3.0",
                "1cee2f53d4854e0c8b6d22bc98c8ad993604063fe929f771169f741695e59150",
            ),
            descriptor,
        )
        self.assertEqual((plan.effect, verify.effect), (Effect.OBSERVE, Effect.OBSERVE))
        self.assertEqual(backup.effect, Effect.WRITE)
        self.assertEqual(backup.resource.value, "backup")
        self.assertEqual(backup.phases, ("cut",))
        self.assertEqual(backup.after, ("plan",))
        self.assertEqual(set(backup.requires), {Condition.FENCED, Condition.QUIESCED})
