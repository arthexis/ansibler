"""Compare the supported systemd properties with a trusted generated fragment."""

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class UnitPolicy:
    path: Path
    fragment: str

    def expected(self) -> dict[str, str]:
        # Narrow generated format. No interpolation or systemd syntax expansion.
        timer = self.path.suffix == ".timer"
        attrs = {
            "Id": self.path.name,
            "FragmentPath": str(self.path),
            "DropInPaths": "",
            "NeedDaemonReload": "no",
            "LoadState": "loaded",
        }
        fields = ("Persistent", "Unit") if timer else ("Type", "ReadWritePaths", "ExecStart")
        for field in fields:
            vals = [
                line[len(field) + 1 :]
                for line in self.fragment.splitlines()
                if line.startswith(field + "=")
            ]
            if field == "Type" and not vals:
                vals = ["simple"]
            if len(vals) != 1 or not vals[0]:
                raise ValueError("ambiguous unit declaration")
            attrs[field] = vals[0]
        if timer:
            if attrs["Persistent"] not in ("true", "false"):
                raise ValueError("unsupported persistence setting")
            attrs["Persistent"] = "yes" if attrs["Persistent"] == "true" else "no"
        return attrs

    def matches(self, properties: str) -> bool:
        expected = self.expected()
        observed: dict[str, str] = {}
        for line in properties.splitlines():
            key, sep, value = line.partition("=")
            if not sep or key in observed:
                return False
            observed[key] = value
        if "ExecStart" in expected:
            value = observed.get("ExecStart", "")
            match = re.fullmatch(r"\{ path=([^ ;]+) ; argv\[\]=([^;]+) ; [^{}]*\}", value)
            if not match or match[1] != expected["ExecStart"].split()[0]:
                return False
            observed["ExecStart"] = match[2]
        return observed == expected
