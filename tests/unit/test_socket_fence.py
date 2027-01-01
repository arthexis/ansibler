import unittest

from collection.plugins.module_utils.socket_fence import SocketRefused, SocketSpec, quiesce


class Reader:
    def __init__(self) -> None:
        self.armed = True
        self.policy = True
        self.live = {"drive.socket", "drive@one.service", "drive@two.service"}
        self.inventory: tuple[str, ...] = ("drive@one.service", "drive@two.service")
        self.events: list[str] = []
        self.inject = False
        self.fail_stop = False

    def fence_intact(self) -> bool:
        return self.armed

    def policy_matches(self, spec: SocketSpec) -> bool:
        return self.policy and spec == SocketSpec("drive", "drive", True)

    def socket_state(self, spec: SocketSpec) -> str:
        return "active" if spec.unit in self.live else "inactive"

    def members(self, spec: SocketSpec) -> tuple[str, ...]:
        if self.inject and len(self.events) >= 3:
            return (*self.inventory, "drive@unexpected.service")
        return self.inventory

    def stop(self, unit: str) -> None:
        self.events.append(unit)
        if not (self.fail_stop and unit.endswith(".service")):
            self.live.discard(unit)

    def inactive_empty(self, unit: str) -> bool:
        return unit not in self.live


class SocketFenceTests(unittest.TestCase):
    def test_ingress_first_and_all_members_observed(self) -> None:
        reader = Reader()
        result = quiesce(SocketSpec("drive", "drive", True), reader)
        self.assertTrue(result.was_active)
        self.assertEqual(
            reader.events, ["drive.socket", "drive@one.service", "drive@two.service"]
        )
        self.assertEqual(result.observed_members, reader.inventory)
        self.assertFalse(reader.live)
        self.assertTrue(reader.armed)

    def test_bad_inventory_and_policy_are_refused_before_stop(self) -> None:
        for fault in ("foreign", "unfenced", "policy", "duplicate"):
            reader = Reader()
            if fault == "foreign":
                reader.inventory = ("other@one.service",)
            elif fault == "duplicate":
                reader.inventory = ("drive@one.service", "drive@one.service")
            elif fault == "unfenced":
                reader.armed = False
            else:
                reader.policy = False
            with self.subTest(fault=fault), self.assertRaises(SocketRefused):
                quiesce(SocketSpec("drive", "drive", True), reader)
            self.assertEqual(reader.events, [])

    def test_failed_member_or_new_instance_is_not_success(self) -> None:
        for fault in ("failed_stop", "new_instance"):
            reader = Reader()
            reader.fail_stop = fault == "failed_stop"
            reader.inject = fault == "new_instance"
            with self.subTest(fault=fault), self.assertRaises(SocketRefused):
                quiesce(SocketSpec("drive", "drive", True), reader)
            self.assertTrue(reader.armed)
            self.assertNotIn("drive.socket", reader.live)

    def test_singleton_mapping_and_invalid_names(self) -> None:
        self.assertEqual(
            SocketSpec("listener", "worker", False).members(("worker.service",)),
            ("worker.service",),
        )
        for spec in (SocketSpec("drive", "other", True), SocketSpec("../drive", "drive", True)):
            with self.assertRaises(SocketRefused):
                spec.validate()
