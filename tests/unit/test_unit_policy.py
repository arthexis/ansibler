import unittest
from pathlib import Path

from collection.plugins.module_utils.unit_policy import UnitPolicy


class EffectivePolicyTests(unittest.TestCase):
    def test_service(self) -> None:
        policy = UnitPolicy(
            Path("/units/example.service"),
            "[Service]\nType=oneshot\nExecStart=/bin/program run\nReadWritePaths=/state\n",
        )
        attrs = policy.expected()
        attrs["ExecStart"] = (
            "{ path=/bin/program ; argv[]=/bin/program run ; ignore_errors=no }"
        )

        def accepted() -> bool:
            return policy.matches("\n".join(f"{k}={v}" for k, v in attrs.items()))

        self.assertTrue(accepted())
        for key, value in (
            ("Type", "simple"),
            ("ReadWritePaths", "/state /other"),
            (
                "ExecStart",
                "{ path=/bin/program ; argv[]=/bin/program stop ; ignore_errors=no }",
            ),
            ("NeedDaemonReload", "yes"),
            ("DropInPaths", "/other"),
        ):
            old = attrs[key]
            attrs[key] = value
            self.assertFalse(accepted())
            attrs[key] = old
        with self.assertRaises(ValueError):
            UnitPolicy(policy.path, policy.fragment + "ReadWritePaths=/other").expected()

    def test_timer(self) -> None:
        policy = UnitPolicy(
            Path("/units/example.timer"), "[Timer]\nPersistent=true\nUnit=example.service"
        )
        data = "\n".join(f"{k}={v}" for k, v in policy.expected().items())
        self.assertTrue(policy.matches(data))
        self.assertFalse(policy.matches(data.replace("Persistent=yes", "Persistent=no")))
        self.assertFalse(policy.matches(data + "\nUnit=example.service"))
        self.assertFalse(policy.matches(data.replace("Unit=example", "Unit=other")))
