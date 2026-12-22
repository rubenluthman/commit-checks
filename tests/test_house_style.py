"""The bundled house-style rules against their fixtures in `tests/house_style/`.

The fixtures hold `@@EMDASH@@`, which is replaced in a temporary copy, so the repository never holds U+2014. The run
installs the Vale grammars for the code file types with `vale sync`, which needs network access.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from support import Base, PKG, VALE

from commit_checks import vale

CORPUS = os.path.join(PKG, "tests", "house_style")
RULES = os.path.join(vale.STYLES, "HouseStyle")
EM_DASH = chr(0x2014)

# Every code file type the rules are written for; the web types run the dash rule alone.
CONFIG = """StylesPath = styles
MinAlertLevel = error

[*.{md,swift,txt,py}]
BasedOnStyles = HouseStyle

[*.{ts,js,svelte,css,html,json,sql}]
HouseStyle.Dashes = YES
"""

PROMOTIONAL = ["seamless", "seamlessly", "cutting-edge", "cutting edge", "game-changer", "game-changers", "game changer",
               "game changers", "game-changing", "revolutionary", "revolutionize", "revolutionizes", "revolutionise",
               "revolutionised", "revolutionizing", "groundbreaking", "ground-breaking", "unleash", "unleashes",
               "unleashed", "unleashing", "world-class", "world class", "state-of-the-art", "state of the art", "blazing",
               "blazingly", "robust solution", "robust solutions", "best-in-class", "best in class"]
FILLER = ["delve", "delves", "delved", "delving", "testament to", "testaments to", "rich tapestry", "beacon of",
          "beacons of", "nestled"]
HEADING_LINES = [16, 18, 20, 22, 24, 26, 28, 30, 32, 34, 36, 38, 40, 42, 44, 46, 48, 50, 52, 54, 56, 58, 60, 62]


class HouseStyleRuleTests(Base):
    CHECK = "vale"

    @classmethod
    def setUpClass(cls):
        cls.exe = VALE
        if not os.path.isfile(cls.exe):
            raise AssertionError("vale is not installed at %s; the rule tests cannot run "
                                 "(run python3 -B -m commit_checks install-tools)" % cls.exe)
        cls.work = os.path.realpath(tempfile.mkdtemp(prefix="cc-style-"))
        cls.addClassCleanup(shutil.rmtree, cls.work, True)
        with open(os.path.join(cls.work, ".vale.ini"), "w", encoding="utf-8") as fh:
            fh.write(CONFIG)
        os.mkdir(os.path.join(cls.work, "styles"))
        for name in os.listdir(CORPUS):
            with open(os.path.join(CORPUS, name), encoding="utf-8") as fh:
                text = fh.read().replace("@@EMDASH@@", EM_DASH)
            with open(os.path.join(cls.work, name), "w", encoding="utf-8") as fh:
                fh.write(text)
        proc = subprocess.run([cls.exe, "sync"], cwd=cls.work, capture_output=True, timeout=600, env=vale.environment())
        if proc.returncode != 0:
            raise AssertionError("vale sync could not install the grammars: %s" % proc.stderr.decode("utf-8", "replace"))

    def alerts(self, name):
        proc = subprocess.run([self.exe, "--output=JSON", name], cwd=self.work, capture_output=True, timeout=300,
                              env=vale.environment())
        self.assertIn(proc.returncode, (0, 1), proc.stderr.decode("utf-8", "replace"))
        vale._refuse_warnings(proc.stderr)  # a skipped rule only warns
        data = json.loads(proc.stdout.decode("utf-8") or "{}")
        return [a for found in data.values() for a in found]

    def matches(self, alerts, rule):
        return {a["Match"].lower() for a in alerts if a["Check"] == "HouseStyle." + rule}

    def checks(self, alerts):
        return sorted(a["Check"].split(".")[1] for a in alerts)

    def test_every_rule_has_a_message_and_the_metadata_matches_vale(self):
        rules = [n for n in os.listdir(RULES) if n.endswith(".yml")]
        self.assertEqual(sorted(rules), ["Dashes.yml", "Filler.yml", "Headings.yml", "Promotional.yml"])
        for name in rules:
            with open(os.path.join(RULES, name), encoding="utf-8") as fh:
                self.assertRegex(fh.read(), r"(?m)^message:", name)
        with open(os.path.join(RULES, "meta.json"), encoding="utf-8") as fh:
            meta = json.load(fh)
        self.assertIn("feed", meta)
        self.assertEqual(meta["vale_version"], ">=" + vale.VALE_VERSION)

    def test_the_two_copies_of_the_heading_units_are_the_same(self):
        with open(os.path.join(RULES, "Headings.yml"), encoding="utf-8") as fh:
            entry = [line for line in fh.read().split("\n") if line.startswith("  - '^")]
        self.assertEqual(len(entry), 1)
        pattern = entry[0][len("  - '"):-1].replace("''", "'")
        before, after = pattern.split(")(?:/(?:")  # the units, then "/" and the units again
        first = before.split("]*(?:", 1)[1]
        second, _, _rest = after.rpartition("|[a-z][\\w-]*))*")
        self.assertIn("Apple", first)  # the split found the units, not an empty string twice
        self.assertEqual(second, first)

    def test_promotional_words_alert(self):
        found = self.matches(self.alerts("should-alert.md"), "Promotional")
        self.assertEqual([w for w in PROMOTIONAL if w not in found], [])

    def test_filler_phrases_alert(self):
        found = self.matches(self.alerts("should-alert.md"), "Filler")
        self.assertEqual([w for w in FILLER if w not in found], [])

    def test_em_dashes_alert_in_prose_and_in_a_code_span(self):
        self.assertEqual(self.checks(self.alerts("should-alert.md")).count("Dashes"), 2)

    def test_title_case_headings_alert_on_their_lines(self):
        lines = sorted(a["Line"] for a in self.alerts("should-alert.md") if a["Check"] == "HouseStyle.Headings")
        self.assertEqual(lines, HEADING_LINES)

    def test_clean_markdown_raises_nothing(self):
        self.assertEqual(self.alerts("should-pass.md"), [])

    def test_swift_flags_the_dash_anywhere_and_words_only_in_comments(self):
        found = self.alerts("ShouldAlert.swift")
        self.assertEqual(self.checks(found).count("Dashes"), 2)
        self.assertIn("seamless", self.matches(found, "Promotional"))
        self.assertEqual([a["Match"].lower() for a in found if a["Check"] == "HouseStyle.Filler"], ["delve"])
        self.assertEqual(self.alerts("ShouldPass.swift"), [])

    def test_text_and_python_run_the_word_rules_and_dashes_never_headings(self):
        self.assertEqual(self.checks(self.alerts("should-alert.txt")), ["Dashes", "Filler", "Promotional"])
        found = sorted("%d %s" % (a["Line"], a["Check"]) for a in self.alerts("should-alert.py"))
        self.assertEqual(found, ["11 HouseStyle.Promotional", "12 HouseStyle.Filler", "2 HouseStyle.Dashes",
                                 "2 HouseStyle.Promotional", "5 HouseStyle.Dashes", "5 HouseStyle.Promotional",
                                 "6 HouseStyle.Filler", "7 HouseStyle.Dashes"])
        for name in ("should-pass.txt", "should-pass.py"):
            with self.subTest(name=name):
                self.assertEqual(self.alerts(name), [])

    def test_web_files_run_the_dash_rule_alone(self):
        for ext, count in (("ts", 2), ("js", 2), ("svelte", 3), ("css", 2), ("html", 3), ("json", 2), ("sql", 2)):
            with self.subTest(ext=ext):
                self.assertEqual(self.checks(self.alerts("should-alert." + ext)), ["Dashes"] * count)
                self.assertEqual(self.alerts("should-pass." + ext), [])

    def test_the_repository_holds_no_em_dash(self):
        proc = subprocess.run(["git", "grep", "--untracked", "-lI", EM_DASH], cwd=PKG, capture_output=True, text=True,
                              timeout=120)
        if not os.path.isdir(os.path.join(PKG, ".git")) and not os.path.isfile(os.path.join(PKG, ".git")):
            self.skipTest("not a git checkout: there is no repository to search")
        self.assertEqual((proc.returncode, proc.stdout), (1, ""), proc.stderr)


if __name__ == "__main__":
    unittest.main()
