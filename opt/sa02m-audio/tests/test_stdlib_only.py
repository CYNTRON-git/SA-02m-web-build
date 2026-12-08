"""No external imports other than Paho, plus the bundled LED peer module.
Keep both edgelinks out of config/media/store imports used by panel CGI."""

from __future__ import annotations

import ast
import os
import sys
import unittest

from . import AUDIO_ROOT

PACKAGE = os.path.join(AUDIO_ROOT, "sa02m_audio")
THIRD_PARTY_ALLOWED = {"paho": {"mqttio.py"}}


def imports_of(path):
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == "sa02m_led":
                for alias in node.names:
                    yield "sa02m_led." + alias.name
            else:
                yield node.module.split(".")[0]


class StdlibOnlyTest(unittest.TestCase):
    def test_only_stdlib_and_paho(self):
        stdlib = set(sys.stdlib_module_names) | {"__future__"}
        modules = sorted(n for n in os.listdir(PACKAGE) if n.endswith(".py"))
        self.assertGreaterEqual(len(modules), 11)
        offenders = []
        for name in modules:
            for top in imports_of(os.path.join(PACKAGE, name)):
                if top in stdlib or top == "sa02m_audio":
                    continue
                if name in THIRD_PARTY_ALLOWED.get(top, set()):
                    continue
                if name == "mqttio.py" and top == "sa02m_led.audio_sidechannel":
                    continue
                offenders.append("%s imports %s" % (name, top))
        self.assertEqual(offenders, [])

    def test_paho_only_in_mqttio(self):
        users = sorted(n for n in os.listdir(PACKAGE) if n.endswith(".py")
                       and "paho" in set(imports_of(os.path.join(PACKAGE, n))))
        self.assertEqual(users, ["mqttio.py"])


if __name__ == "__main__":
    unittest.main()
