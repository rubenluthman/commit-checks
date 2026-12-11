"""The workflows and the checks must name the same tool versions."""
import os
import re
import unittest

from support import PKG

from commit_checks import engine, vale

WORKFLOWS = ("templates/workflows/commit-checks.yml", ".github/workflows/ci.yml")
# Each pattern captures a version: the step name, the release tag in the URL and the archive file name.
PATTERNS = {
    "gitleaks": (engine.GITLEAKS_VERSION, (r"name: Install gitleaks (\S+)", r"/gitleaks/releases/download/v([^/]+)/",
                                           r"/gitleaks_([0-9][^_]*)_")),
    "Vale": (vale.VALE_VERSION, (r"name: Install Vale (\S+)", r"/vale/releases/download/v([^/]+)/",
                                 r"/vale_([0-9][^_]*)_")),
}


class VersionTests(unittest.TestCase):
    def test_every_workflow_installs_the_versions_the_checks_expect(self):
        for path in WORKFLOWS:
            with open(os.path.join(PKG, path), encoding="utf-8") as fh:
                text = fh.read()
            for tool, (want, patterns) in PATTERNS.items():
                for pattern in patterns:
                    with self.subTest(path=path, tool=tool, pattern=pattern):
                        self.assertEqual(set(re.findall(pattern, text)), {want})


if __name__ == "__main__":
    unittest.main()
