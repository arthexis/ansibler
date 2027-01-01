"""Import the fixture without allowing any real service or file operation."""

import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from tests.vm import guest


class GuestIsolationTests(unittest.TestCase):
    def test_imported_adapter_refuses_effects(self) -> None:
        state = Path("/unused")
        with ExitStack() as stack:
            effects = [
                stack.enter_context(patch(name))
                for name in (
                    "subprocess.check_output",
                    "os.kill",
                    "time.clock_settime",
                    "os.fork",
                    "os.open",
                    "pathlib.Path.open",
                    "pathlib.Path.write_text",
                    "pathlib.Path.write_bytes",
                    "pathlib.Path.mkdir",
                    "pathlib.Path.touch",
                    "pathlib.Path.unlink",
                )
            ]
            with patch.object(Path, "read_text", return_value="quiet"):
                for operation in (
                    lambda: guest.Guest(state),
                    lambda: guest.install(state),
                    lambda: guest.ctl("show", "unused"),
                    lambda: guest.record(state, "unused"),
                    lambda: guest.exercise("normal", "verified"),
                    guest.calendar_case,
                    guest.socket_case,
                    lambda: guest.SocketFixture(state),
                    lambda: guest.Database(state),
                    lambda: guest.sql_child(state, "seed", ""),
                    lambda: guest.sql_case("dbok"),
                    lambda: guest.sql_blocked("dbeio"),
                    lambda: guest.writer("dbkill"),
                    lambda: guest.await_file(state),
                    lambda: guest.lease("calendar", guest.A).__enter__(),
                    guest.main,
                ):
                    with self.assertRaises(PermissionError):
                        operation()
            for effect in effects:
                effect.assert_not_called()

    def test_reader_rechecks_guest_before_use(self) -> None:
        with patch.object(Path, "read_text", side_effect=["ansibler.disposable=1", "QEMU"]):
            adapter = guest.Guest(Path("/interrupted"))
        with (
            patch.object(Path, "read_text", side_effect=["ansibler.disposable=1", "other"]),
            patch("os.kill") as kill,
            patch.object(Path, "touch") as touch,
        ):
            with (
                self.assertRaises(PermissionError),
                adapter.restart(guest.SPEC.order(), guest.A),
            ):
                self.fail("guest restart entered")
            kill.assert_not_called()
            touch.assert_not_called()
        with (
            patch.object(Path, "read_text", side_effect=FileNotFoundError),
            patch("subprocess.check_output") as run,
        ):
            with self.assertRaises(PermissionError):
                adapter.stop("unused")
            run.assert_not_called()
