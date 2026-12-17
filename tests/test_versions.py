"""The workflows and the checks must name the same tool versions."""
import os
import re
import unittest

from support import PKG

from commit_checks import engine, tools, vale

WORKFLOWS = ("templates/workflows/commit-checks.yml", ".github/workflows/ci.yml")
# Each pattern captures a version: the step name, the release tag in the URL and the archive file name.
PATTERNS = {
    "Vale": (vale.VALE_VERSION, (r"name: Install Vale (\S+)", r"/vale/releases/download/v([^/]+)/",
                                 r"/vale_([0-9][^_]*)_")),
}


class VersionTests(unittest.TestCase):
    def test_every_workflow_installs_the_scanner_through_the_package(self):
        for path in WORKFLOWS:
            with open(os.path.join(PKG, path), encoding="utf-8") as fh:
                text = fh.read()
            with self.subTest(path=path):
                self.assertIn("install-tools", text)
                self.assertNotIn("gitleaks", text.lower())

    def test_the_engine_and_the_tools_table_name_one_version(self):
        self.assertEqual(engine.BETTERLEAKS_VERSION, tools.TOOLS["betterleaks"]["version"])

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
