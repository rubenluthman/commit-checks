"""The workflows and the checks must name the same tool versions."""
import os
import re
import unittest

from support import PKG

from commit_checks import engine, tools

WORKFLOWS = ("templates/workflows/commit-checks.yml", ".github/workflows/ci.yml")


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

    def test_no_workflow_installs_vale_itself(self):
        for path in WORKFLOWS:
            with open(os.path.join(PKG, path), encoding="utf-8") as fh:
                text = fh.read()
            with self.subTest(path=path):
                self.assertNotIn("/vale/releases", text)  # install-tools holds the one pin
                self.assertNotIn("vale_", text)

    def test_ci_tests_the_fallback_the_named_python_and_the_next_pre_release(self):
        with open(os.path.join(PKG, ".github/workflows/ci.yml"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("python: system", text)  # the system 3.9, the loader's fallback
        self.assertIn("(3, 9)", text)
        self.assertEqual(len(re.findall(r'python: "3\.15"', text)), 2)
        self.assertEqual(len(re.findall(r'python: "3\.16"', text)), 1)
        self.assertIn("allow-prereleases: true", text)
        self.assertNotIn("continue-on-error", text)


if __name__ == "__main__":
    unittest.main()
