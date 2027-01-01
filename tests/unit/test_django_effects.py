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
