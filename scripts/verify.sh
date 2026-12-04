#!/usr/bin/env bash
set -euo pipefail
test "$(node --version)" = "v24.22.3"
python - <<'PY'
import platform
import sys
from importlib.metadata import version
from pathlib import Path
assert sys.version_info[:3] == (3, 12, 16), sys.version
assert platform.system() == "Linux" and platform.machine() == "x86_64"
for line in Path("requirements-pilot.lock").read_text().splitlines():
    name, pin = line.split()[0].split("==")
    assert version(name) == pin, (name, version(name), pin)
PY
python -m conformance.contracts
python - <<'PY'
import unittest
suite = unittest.defaultTestLoader.discover("tests")
result = unittest.TextTestRunner(verbosity=2).run(suite)
if not result.wasSuccessful() or result.skipped or not result.testsRun:
    raise SystemExit(1)
PY
python -m examples.demo | node examples/read-snapshot.mjs
