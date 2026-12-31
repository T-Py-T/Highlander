"""Dependency pins never fall back below the combined Dependabot update.

One pull request carried Dependabot's actions/setup-python 7.1.0 (#88) and
gitleaks v8.30.1 (#89) into main so both updates land and close together. A
later merge that restores an older pin would undo them; newer pins from future
Dependabot updates still pass.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS_WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"
PRE_COMMIT_CONFIG = ROOT / ".pre-commit-config.yaml"

SETUP_PYTHON_FLOOR = (7, 1, 0)
GITLEAKS_FLOOR = (8, 30, 1)

SETUP_PYTHON_PIN = re.compile(
    r"uses:\s*actions/setup-python@[0-9a-f]{40}\s*#\s*v(\d+\.\d+\.\d+)"
)
GITLEAKS_REV = re.compile(
    r"repo:\s*https://github\.com/gitleaks/gitleaks\s*\n\s*rev:\s*v?(\d+\.\d+\.\d+)"
)


def release(text):
    return tuple(int(part) for part in text.split("."))


class DependencyFloorTests(unittest.TestCase):
    def test_setup_python_pin_is_at_least_dependabot_88(self):
        tags = SETUP_PYTHON_PIN.findall(CHECKS_WORKFLOW.read_text(encoding="utf-8"))
        self.assertTrue(tags, "no SHA-pinned actions/setup-python with a version comment")
        for tag in tags:
            with self.subTest(tag=tag):
                self.assertGreaterEqual(release(tag), SETUP_PYTHON_FLOOR)

    def test_gitleaks_hook_rev_is_at_least_dependabot_89(self):
        revs = GITLEAKS_REV.findall(PRE_COMMIT_CONFIG.read_text(encoding="utf-8"))
        self.assertTrue(revs, "no gitleaks hook rev in .pre-commit-config.yaml")
        for rev in revs:
            with self.subTest(rev=rev):
                self.assertGreaterEqual(release(rev), GITLEAKS_FLOOR)


if __name__ == "__main__":
    unittest.main()
