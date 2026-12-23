"""Run the local test suite in a clean, test-only environment.

Usage: .venv313-review/Scripts/python.exe -I scripts/run_local_tests.py
"""

import os
import subprocess
import sys
from pathlib import Path

# Project root is the parent of this scripts/ directory.
ROOT = Path(__file__).resolve().parents[1]

# Windows system, executable lookup, temp and home variables only.
ALLOWED_ENV = {
    "systemroot",
    "windir",
    "systemdrive",
    "comspec",
    "path",
    "pathext",
    "temp",
    "tmp",
    "userprofile",
    "homedrive",
    "homepath",
}

# Test-safe settings; nothing else (e.g. production secrets) is inherited.
TEST_ENV = {
    "APP_ENV": "testing",
    "DATABASE_URL": "sqlite://",
    "SECRET_KEY": "local-test-only",
    "PYTHON_DOTENV_DISABLED": "1",
}


def main() -> int:
    env = {key: value for key, value in os.environ.items() if key.lower() in ALLOWED_ENV}
    env.update(TEST_ENV)

    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=ROOT,
        env=env,
        check=False,
    )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
