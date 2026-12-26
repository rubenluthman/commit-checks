"""roll-out and pins for the Swift library pin types (markdown-engine, apple-dev-support) and the shell pin type
(model-works), and the list keys they add. Fixtures only; consumer names are made up."""
import json
import os
import signal
import subprocess
import sys
from unittest import mock

from support import env_for
from test_rollout import RollOutBase, git, read, wait_until, write

MERGED_NAMES = ("apple-app-support", "apple-test-support")
SWIFT_NAMES = ("markdown-engine", "apple-dev-support")
MANIFEST = ('// swift-tools-version: 6.0\nimport PackageDescription\nlet package = Package(\n  name: "App",\n  dependencies: [\n'
            '    // pinned\n    .package(url: "https://github.com/%(owner)s/%(name)s%(git)s", %(req)s),\n'
            '    .package(url: "https://github.com/acme/other.git", exact: "1.0.0")\n  ]\n)\n')
RESOLVED = ('{\n  "originHash" : "abc",\n  "pins" : [\n    {\n      "identity" : "%(name)s",\n      "kind" : "remoteSourceControl",\n'
            '      "location" : "https://github.com/acme/%(name)s",\n      "state" : {\n        "revision" : "%(rev)s",\n        "version" : "%(ver)s"\n      }\n    },\n'
            '    {\n      "identity" : "other",\n      "kind" : "remoteSourceControl",\n      "location" : "https://github.com/acme/other.git",\n'
            '      "state" : {\n        "revision" : "1111111111111111111111111111111111111111",\n        "version" : "1.0.0"\n      }\n    }\n  ],\n  "version" : 3\n}\n')
XCPROJ = ('{\n  "packages": [\n    {\n      "kind": "remote",\n      "repository": "https://github.com/acme/%(name)s",\n      "version": {\n%(req)s      },\n    }, {\n'
          '      "kind": "local",\n      "path": "Packages/Core",\n    },\n  ],\n}\n')
PBX = ('\t\tAB12 /* XCRemoteSwiftPackageReference "%(name)s" */ = {\n\t\t\tisa = XCRemoteSwiftPackageReference;\n\t\t\trepositoryURL = "https://github.com/acme/%(name)s";\n'
       '\t\t\trequirement = {\n\t\t\t\tkind = %(kind)s;\n\t\t\t\tversion = %(ver)s;\n\t\t\t};\n\t\t};\n')
XC_RESOLVED = "App.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
SHELL = '#!/bin/sh\nset -eu\n# the evals pin\nEVALS_TAG="%(tag)s"\nEVALS_COMMIT="%(commit)s"  # pinned\necho "run $EVALS_TAG"\n'


REQ = ("# tools, one per line\nfonttools==4.0.0\n"
       "typeface-production[checks] @ git+https://example.com/acme/typeface-production@%(commit)s  # %(tag)s\n"
       "typeface-production-extras==1.0\n# typeface-production is pinned above\npytest>=8\n")
# Stands in for venv/bin/pip: venv/installed holds the commit last force-reinstalled, and `install -r` fails when the
# requirements file holds a commit listed in .git/pip-fail.
FAKE_PIP = ('#!/bin/sh\necho "$*" >> .git/pip-runs\ncase "$2" in\n'
            '--no-deps) echo "${4##*@}" > venv/installed ;;\n'
            '-r) if [ -f .git/pip-fail ] && grep -q -f .git/pip-fail "$3"; then echo "no such release" >&2; exit 1; fi ;;\n'
            'esac\n')
LOOK = "cp venv/installed .git/verify-installed && test -f node_modules/marker && cp .git/commit-checks-roll-out.json .git/record-seen"


def manifest(name, req, owner="acme", git_suffix=""):
    return MANIFEST % {"name": name, "req": req, "owner": owner, "git": git_suffix}


class PinTypeBase(RollOutBase):
    def setUp(self):
        super().setUp()
        self.sha = {t: self.tag_commit(t) for t in ("v1.0.0", "v1.0.1", "v1.1.0")}

    def app(self, name, content, packages, **extra):
        while os.path.exists(os.path.join(self.tmp, "apps", name)):  # a subtest loop makes the same app again
            name += "x"
        root = self.make_consumer(name, checks=False, packages=packages)
        for rel, text in content.items():
            write(os.path.join(root, rel), text)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "chore: add pins")
        git(root, "push", "-q", "origin", "main")
        self.consumers[-1].update(extra)
        return root

    def go(self, package, tag, *flags):
        env = {package.upper().replace("-", "_") + "_PATH": self.pkg}
        return self.roll(None, *flags, pins={package: tag}, env=env)

    def pins(self, *packages, extra=None, as_json=False):
        argv = [sys.executable, "-m", "commit_checks", "pins", "--list", self.write_list(extra)]
        for p in packages:
            argv += ["--package", p]
        if as_json:
            argv.append("--json")
        return subprocess.run(argv, cwd=self.tmp, capture_output=True, text=True, env=env_for(), errors="replace")


class TestSwiftLibraryTypes(PinTypeBase):
    def test_manifest_exact_is_moved_with_its_resolved_file_for_each_package(self):
        for name in SWIFT_NAMES:
            with self.subTest(name=name):
                root = self.app("app-" + name, {
                    "Package.swift": manifest(name, 'exact: "1.0.0"'),
                    "Package.resolved": RESOLVED % {"name": name, "rev": self.sha["v1.0.0"], "ver": "1.0.0"}}, [name])
                proc = self.go(name, "v1.1.0", "--apply")
                self.assertPasses(proc)
                self.assertEqual(git(root, "log", "-1", "--format=%s"), "build: pin %s at v1.1.0" % name)
                self.assertEqual(read(os.path.join(root, "Package.swift")), manifest(name, 'exact: "1.1.0"'))
                self.assertEqual(read(os.path.join(root, "Package.resolved")), RESOLVED % {"name": name, "rev": self.sha["v1.1.0"], "ver": "1.1.0"})
                self.assertEqual(git(root, "status", "--porcelain"), "")

    def test_any_owner_and_a_dot_git_suffix_match_and_dot_exact_form(self):
        root = self.app("alpha", {"Package.swift": manifest("markdown-engine", '.exact("1.0.0")', owner="someone-else", git_suffix=".git")}, ["markdown-engine"])
        self.assertPasses(self.go("markdown-engine", "v1.0.1", "--apply"))
        self.assertEqual(read(os.path.join(root, "Package.swift")), manifest("markdown-engine", '.exact("1.0.1")', owner="someone-else", git_suffix=".git"))

    def test_another_package_with_a_longer_name_is_not_this_one(self):
        self.app("alpha", {"Package.swift": manifest("markdown-engine-extras", 'exact: "1.0.0"')}, ["markdown-engine"])
        proc = self.go("markdown-engine", "v1.1.0")
        self.assertBlocks(proc)
        self.assertIn("listed as loading markdown-engine, but no pin found", proc.stdout)

    def test_xcode_one_patch_range_and_its_resolved_file(self):
        rng = '        "version-range-min": "%s",\n        "version-range-max": "%s",\n'
        root = self.app("alpha", {
            "App.xcodeproj/project.xcproj": XCPROJ % {"name": "apple-dev-support", "req": rng % ("1.0.0", "1.0.1")},
            XC_RESOLVED: RESOLVED % {"name": "apple-dev-support", "rev": self.sha["v1.0.0"], "ver": "1.0.0"}}, ["apple-dev-support"])
        self.assertPasses(self.go("apple-dev-support", "v1.1.0", "--apply"))
        self.assertEqual(read(os.path.join(root, "App.xcodeproj/project.xcproj")), XCPROJ % {"name": "apple-dev-support", "req": rng % ("1.1.0", "1.1.1")})
        self.assertEqual(read(os.path.join(root, XC_RESOLVED)), RESOLVED % {"name": "apple-dev-support", "rev": self.sha["v1.1.0"], "ver": "1.1.0"})
        self.assertEqual(git(root, "log", "-1", "--format=%s"), "build: pin apple-dev-support at v1.1.0")

    def test_xcode_exact_version_in_a_classic_project_file(self):
        root = self.app("alpha", {"App.xcodeproj/project.pbxproj": PBX % {"name": "apple-dev-support", "kind": "exactVersion", "ver": "1.0.0"}}, ["apple-dev-support"])
        proc = self.go("apple-dev-support", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertEqual(read(os.path.join(root, "App.xcodeproj/project.pbxproj")), PBX % {"name": "apple-dev-support", "kind": "exactVersion", "ver": "1.1.0"})
        self.assertIn("project.xcworkspace/xcshareddata/swiftpm/Package.resolved is missing; not created", proc.stdout)

    def test_a_range_is_manual_and_exit_1_without_library(self):
        for req in ('.upToNextMinor(from: "1.0.0")', 'from: "1.0.0"', '.upToNextMajor(from: "1.0.0")'):
            with self.subTest(req=req):
                root = self.app("lib", {"Package.swift": manifest("markdown-engine", req)}, ["markdown-engine"])
                head = git(root, "rev-parse", "HEAD")
                proc = self.go("markdown-engine", "v1.1.0", "--apply")
                self.assertBlocks(proc)
                self.assertIn("MANUAL", proc.stdout)
                self.assertEqual(git(root, "rev-parse", "HEAD"), head)
                self.consumers.clear()

    def test_a_range_under_library_is_range_and_exit_0(self):
        for req in ('.upToNextMinor(from: "1.0.0")', 'from: "1.0.0"', '.upToNextMajor(from: "1.0.0")'):
            with self.subTest(req=req):
                root = self.app("lib", {"Package.swift": manifest("markdown-engine", req)}, ["markdown-engine"], library=True)
                head = git(root, "rev-parse", "HEAD")
                proc = self.go("markdown-engine", "v1.1.0", "--apply")
                self.assertPasses(proc)
                self.assertIn("RANGE", proc.stdout)
                self.assertIn("Package.swift", proc.stdout)
                self.assertNotIn("MANUAL", proc.stdout)
                self.assertEqual(git(root, "rev-parse", "HEAD"), head)
                self.consumers.clear()

    def test_library_does_not_excuse_a_branch(self):
        self.app("lib", {"Package.swift": manifest("markdown-engine", 'branch: "main"')}, ["markdown-engine"], library=True)
        proc = self.go("markdown-engine", "v1.1.0")
        self.assertBlocks(proc)
        self.assertIn("MANUAL", proc.stdout)

    def test_a_library_range_in_an_xcode_project_is_range(self):
        pbx = PBX % {"name": "apple-dev-support", "kind": "upToNextMinorVersion", "ver": "1.0.0"}
        self.app("lib", {"App.xcodeproj/project.pbxproj": pbx}, ["apple-dev-support"], library=True)
        proc = self.go("apple-dev-support", "v1.1.0")
        self.assertPasses(proc)
        self.assertIn("RANGE", proc.stdout)
        self.consumers.clear()
        self.app("lib2", {"App.xcodeproj/project.pbxproj": pbx}, ["apple-dev-support"])
        self.assertBlocks(self.go("apple-dev-support", "v1.1.0"))

    def test_a_local_path_is_local(self):
        manifest_text = ('// swift-tools-version: 6.0\nimport PackageDescription\nlet package = Package(\n  name: "App",\n  dependencies: [\n'
                         '    .package(path: "../markdown-engine")\n  ]\n)\n')
        self.app("alpha", {"Package.swift": manifest_text}, ["markdown-engine"])
        proc = self.go("markdown-engine", "v1.1.0")
        self.assertPasses(proc)
        self.assertIn("LOCAL", proc.stdout)

    def test_local_path_in_an_xcode_project_is_local(self):
        pbx = ('\t\tAB12 /* XCLocalSwiftPackageReference "../markdown-engine" */ = {\n\t\t\tisa = XCLocalSwiftPackageReference;\n'
               '\t\t\trelativePath = "../markdown-engine";\n\t\t};\n')
        self.app("alpha", {"App.xcodeproj/project.pbxproj": pbx}, ["markdown-engine"])
        proc = self.go("markdown-engine", "v1.1.0")
        self.assertPasses(proc)
        self.assertIn("LOCAL", proc.stdout)

    def test_pins_reads_each_swift_package_in_text_and_json(self):
        self.app("alpha", {"Package.swift": manifest("markdown-engine", 'exact: "1.0.0"'),
                           "Package.resolved": RESOLVED % {"name": "markdown-engine", "rev": self.sha["v1.0.0"], "ver": "1.0.0"}}, ["markdown-engine"])
        self.app("lib", {"Package.swift": manifest("apple-dev-support", '.upToNextMinor(from: "1.0.0")')}, ["apple-dev-support"], library=True)
        proc = self.pins("markdown-engine", "apple-dev-support")
        self.assertPasses(proc)
        self.assertIn("markdown-engine", proc.stdout)
        self.assertIn("1.0.0", proc.stdout)
        data = json.loads(self.pins("markdown-engine", "apple-dev-support", as_json=True).stdout)
        by = {c["name"]: c["packages"] for c in data["consumers"]}
        self.assertEqual(by["alpha"]["markdown-engine"]["version"], "1.0.0")
        self.assertTrue(by["alpha"]["markdown-engine"]["forms"][0]["editable"])
        self.assertEqual(by["lib"]["apple-dev-support"]["forms"][0]["requirement"], {"type": "upToNextMinor", "version": "1.0.0"})
        self.assertFalse(by["lib"]["apple-dev-support"]["forms"][0]["editable"])


class TestShellPin(PinTypeBase):
    def evals(self, text=None, tag="v1.0.0", **extra):
        text = text if text is not None else SHELL % {"tag": tag, "commit": self.sha[tag]}
        return self.app("evals-app", {"scripts/eval.sh": text}, ["model-works"], files={"model-works": "scripts/eval.sh"}, **extra)

    def test_edits_both_values_and_leaves_every_other_byte(self):
        root = self.evals()
        proc = self.go("model-works", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertEqual(read(os.path.join(root, "scripts/eval.sh")), SHELL % {"tag": "v1.1.0", "commit": self.sha["v1.1.0"]})
        self.assertEqual(git(root, "log", "-1", "--format=%s"), "build: pin model-works at v1.1.0")
        self.assertEqual(git(root, "show", "--name-only", "--format=", "HEAD"), "scripts/eval.sh")

    def test_crlf_line_endings_survive(self):
        text = (SHELL % {"tag": "v1.0.0", "commit": self.sha["v1.0.0"]}).replace("\n", "\r\n")
        root = self.evals(text)
        self.assertPasses(self.go("model-works", "v1.1.0", "--apply"))
        with open(os.path.join(root, "scripts/eval.sh"), "rb") as fh:
            self.assertEqual(fh.read(), (SHELL % {"tag": "v1.1.0", "commit": self.sha["v1.1.0"]}).replace("\n", "\r\n").encode())

    def test_already_current(self):
        root = self.evals(tag="v1.1.0")
        head = git(root, "rev-parse", "HEAD")
        proc = self.go("model-works", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertIn("CURRENT", proc.stdout)
        self.assertEqual(git(root, "rev-parse", "HEAD"), head)

    def test_a_wrong_commit_with_the_right_tag_is_moved(self):
        root = self.evals(SHELL % {"tag": "v1.1.0", "commit": "0" * 40})
        self.assertPasses(self.go("model-works", "v1.1.0", "--apply"))
        self.assertIn(self.sha["v1.1.0"], read(os.path.join(root, "scripts/eval.sh")))

    def test_a_missing_doubled_or_malformed_line_is_refused_and_nothing_is_edited(self):
        good = SHELL % {"tag": "v1.0.0", "commit": self.sha["v1.0.0"]}
        cases = {
            "no tag line": (good.replace('EVALS_TAG="v1.0.0"\n', ""), "no EVALS_TAG line"),
            "no commit line": (good.replace('EVALS_COMMIT="%s"  # pinned\n' % self.sha["v1.0.0"], ""), "no EVALS_COMMIT line"),
            "tag twice": (good + 'EVALS_TAG="v1.0.1"\n', "EVALS_TAG is set 2 times"),
            "commit twice": (good + 'EVALS_COMMIT="%s"\n' % self.sha["v1.0.1"], "EVALS_COMMIT is set 2 times"),
            "tag without quotes": (good.replace('EVALS_TAG="v1.0.0"', "EVALS_TAG=v1.0.0"), "EVALS_TAG is not written as"),
            "tag not a release": (good.replace('"v1.0.0"', '"main"'), "EVALS_TAG holds 'main', not a tag"),
            "short commit": (good.replace(self.sha["v1.0.0"], self.sha["v1.0.0"][:12]), "EVALS_COMMIT holds %r, not a 40-character commit" % self.sha["v1.0.0"][:12]),
            "tag spelled by a variable": (good.replace('EVALS_TAG="v1.0.0"', 'EVALS_TAG="$X"'), "EVALS_TAG holds '$X', not a tag"),
        }
        for label, (text, reason) in cases.items():
            with self.subTest(label):
                root = self.evals(text)
                head = git(root, "rev-parse", "HEAD")
                proc = self.go("model-works", "v1.1.0", "--apply")
                self.assertBlocks(proc)
                self.assertIn("BLOCKED", proc.stdout)
                self.assertIn("scripts/eval.sh: " + reason, proc.stdout)
                self.assertEqual(git(root, "rev-parse", "HEAD"), head)
                self.assertEqual(git(root, "status", "--porcelain"), "")
                self.consumers.clear()

    def test_an_entry_without_a_files_path_is_blocked(self):
        self.app("evals-app", {"scripts/eval.sh": SHELL % {"tag": "v1.0.0", "commit": self.sha["v1.0.0"]}}, ["model-works"])
        proc = self.go("model-works", "v1.1.0")
        self.assertBlocks(proc)
        self.assertIn("no pin found", proc.stdout)

    def test_pins_reads_the_shell_pin_in_text_and_json(self):
        self.evals()
        self.assertIn("v1.0.0", self.pins("model-works").stdout)
        data = json.loads(self.pins("model-works", as_json=True).stdout)
        pk = data["consumers"][0]["packages"]["model-works"]
        self.assertEqual(pk["version"], "v1.0.0")
        self.assertEqual(pk["forms"][0]["kind"], "shell")
        self.assertEqual(pk["forms"][0]["file"], "scripts/eval.sh")
        self.assertEqual(pk["forms"][0]["resolved"]["revision"], self.sha["v1.0.0"])

    def test_pins_reports_a_malformed_shell_pin_as_a_problem(self):
        self.evals(SHELL % {"tag": "v1.0.0", "commit": self.sha["v1.0.0"]} + 'EVALS_TAG="v1.0.1"\n')
        out = self.pins("model-works").stdout
        self.assertIn("EVALS_TAG is set 2 times", out)


class TestPipPin(PinTypeBase):
    PKG = "typeface-production"

    def fonts(self, text=None, tag="v1.0.0", gate=LOOK, venv=True):
        text = text if text is not None else REQ % {"tag": tag, "commit": self.sha[tag]}
        root = self.app("fonts-app", {"requirements.txt": text}, [self.PKG], files={self.PKG: "requirements.txt"},
                        checks={self.PKG: ["sh", "-c", gate]})
        write(os.path.join(root, ".git/info/exclude"), "venv/\nnode_modules/\n")
        write(os.path.join(root, "node_modules/marker"), "x\n")
        if venv:
            write(os.path.join(root, "venv/bin/pip"), FAKE_PIP, 0o755)
            write(os.path.join(root, "venv/installed"), self.sha[tag] + "\n")
        return root

    def later(self):
        """A commit in the package that no release holds."""
        git(self.pkg, "commit", "-q", "--allow-empty", "-m", "later")
        return git(self.pkg, "rev-parse", "HEAD")

    def move(self, *flags):
        return self.go(self.PKG, "v1.1.0", "--apply", *flags)

    def requirements(self, root):
        with open(os.path.join(root, "requirements.txt"), "rb") as fh:
            return fh.read().decode()

    def installed(self, root):
        return read(os.path.join(root, "venv/installed")).strip()

    def pip_runs(self, root):
        path = os.path.join(root, ".git/pip-runs")
        return read(path).splitlines() if os.path.exists(path) else []

    def runs_for(self, tag):
        return ["install --no-deps --force-reinstall typeface-production[checks] @ "
                "git+https://example.com/acme/typeface-production@" + self.sha[tag], "install -r requirements.txt"]

    def assert_put_back(self, root, head):
        self.assertUntouched(root, head)
        self.assertEqual(self.installed(root), self.sha["v1.0.0"])
        self.assertTrue(os.path.isfile(os.path.join(root, "node_modules/marker")))  # no npm ran, so it stays
        self.assertEqual(self.pip_runs(root), self.runs_for("v1.1.0") + self.runs_for("v1.0.0"))
        self.assertFalse(os.path.exists(os.path.join(root, ".git/commit-checks-roll-out.json")))

    def test_pins_reads_the_line(self):
        root = self.fonts()
        proc = self.pins(self.PKG, as_json=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = proc.stdout
        for part in ('"pip"', '"v1.0.0"', self.sha["v1.0.0"], '"requirements.txt"'):
            self.assertIn(part, out)
        self.assertEqual(self.pip_runs(root), [])

    def test_a_move_edits_the_commit_and_the_comment_and_installs_before_the_gate(self):
        root = self.fonts()
        self.assertPasses(self.move())
        self.assertEqual(self.requirements(root), REQ % {"tag": "v1.1.0", "commit": self.sha["v1.1.0"]})
        self.assertEqual(git(root, "log", "-1", "--format=%s"), "build: pin typeface-production at v1.1.0")
        self.assertEqual(git(root, "show", "--name-only", "--format=", "HEAD"), "requirements.txt")
        self.assertEqual(self.pip_runs(root), self.runs_for("v1.1.0"))
        self.assertEqual(read(os.path.join(root, ".git/verify-installed")).strip(), self.sha["v1.1.0"])  # the gate saw it
        record = json.loads(read(os.path.join(root, ".git/record-seen")))
        self.assertEqual(record["reinstall"], [[self.PKG, "requirements.txt"]])

    def test_a_commit_between_two_releases_moves_and_gets_the_comment(self):
        """v1.1.0 holds the commit, so the move goes forward; `pins` names the line until then."""
        for end in ("\n", "\r\n"):
            with self.subTest(end=end):
                self.consumers.clear()
                text = (REQ % {"tag": "v1.0.0", "commit": self.sha["v1.0.0"]}).replace("  # v1.0.0", "").replace("\n", end)
                root = self.fonts(text)
                self.assertIn("with no release named after it", self.pins(self.PKG).stdout)
                proc = self.move()
                self.assertPasses(proc)
                self.assertEqual(self.requirements(root), (REQ % {"tag": "v1.1.0", "commit": self.sha["v1.1.0"]}).replace("\n", end))
                self.assertEqual(self.pip_runs(root), self.runs_for("v1.1.0"))

    def test_crlf_and_another_spelling_of_the_name_are_kept(self):
        text = (REQ % {"tag": "v1.0.0", "commit": self.sha["v1.0.0"]}).replace("typeface-production[", "Typeface_Production[")
        text = text.replace("\n", "\r\n")
        root = self.fonts(text)
        self.assertPasses(self.move())
        self.assertEqual(self.requirements(root), text.replace(self.sha["v1.0.0"], self.sha["v1.1.0"]).replace("# v1.0.0", "# v1.1.0"))

    def test_already_current_installs_nothing(self):
        root = self.fonts(tag="v1.1.0")
        head = self.head(root)
        proc = self.move()
        self.assertPasses(proc)
        self.assertIn("CURRENT", proc.stdout)
        self.assertEqual(self.head(root), head)
        self.assertEqual(self.pip_runs(root), [])

    def test_a_line_it_cannot_trust_is_refused_and_nothing_is_edited_or_installed(self):
        good = REQ % {"tag": "v1.0.0", "commit": self.sha["v1.0.0"]}
        line = good.split("\n")[2]
        cases = {
            "missing": (good.replace(line + "\n", ""), "0 lines"),
            "doubled": (good + line + "\n", "2 lines"),
            "also without a URL": (good + "typeface_production>=1\n", "2 lines"),
            "a tag instead of a commit": (good.replace(self.sha["v1.0.0"], "v1.0.0"), "not written as"),
            "a short commit": (good.replace(self.sha["v1.0.0"], self.sha["v1.0.0"][:12]), "not written as"),
            "no comment and a commit the release lacks": (good.replace(self.sha["v1.0.0"] + "  # v1.0.0", "1" * 40), "does not hold"),
            "no comment and a later commit than the release": (good.replace(self.sha["v1.0.0"] + "  # v1.0.0", self.later()), "does not hold"),
            "a comment that is no release": (good.replace("# v1.0.0", "# latest"), "not written as"),
            "another release's tag": (good.replace("# v1.0.0", "# v1.0.1"), "another commit"),
            "a tag the package lacks": (good.replace("# v1.0.0", "# v9.9.9"), "not a tag"),
        }
        for label, (text, why) in cases.items():
            with self.subTest(label):
                self.consumers.clear()
                root = self.fonts(text)
                head = self.head(root)
                proc = self.move()
                self.assertBlocks(proc)
                self.assertIn(why, proc.stdout)
                self.assertUntouched(root, head)
                self.assertEqual(self.pip_runs(root), [])

    def test_an_untracked_file_is_refused(self):
        root = self.fonts()
        git(root, "rm", "-q", "--cached", "requirements.txt")
        write(os.path.join(root, ".git/info/exclude"), "venv/\nnode_modules/\nrequirements.txt\n")
        git(root, "commit", "-q", "-m", "chore: untrack")
        head = self.head(root)
        proc = self.move()
        self.assertBlocks(proc)
        self.assertIn("BLOCKED        fonts-app: requirements.txt is not a tracked file", proc.stdout)
        self.assertEqual(self.head(root), head)
        self.assertEqual(self.requirements(root), REQ % {"tag": "v1.0.0", "commit": self.sha["v1.0.0"]})
        self.assertEqual(self.pip_runs(root), [])

    def test_without_a_venv_the_move_is_blocked_even_in_a_dry_run(self):
        root = self.fonts(venv=False)
        head = self.head(root)
        for flags in ((), ("--apply",)):
            proc = self.go(self.PKG, "v1.1.0", *flags)
            self.assertBlocks(proc)
            self.assertIn("no venv/bin/pip", proc.stdout)
            self.assertUntouched(root, head)

    def test_a_venv_without_pip_is_filled_with_uv(self):
        """uv makes a venv without pip. A failed gate puts the old release back with uv too."""
        tools = os.path.join(self.tmp, "uv-bin")
        # drops `pip install --python venv/bin/python`, then does what the stand-in for pip does
        write(os.path.join(tools, "uv"), FAKE_PIP.replace("#!/bin/sh\n", '#!/bin/sh\ntest "$1 $2 $3 $4" = "pip install --python venv/bin/python" || exit 9\n'
                                                          "shift 4\nset -- install \"$@\"\n", 1), 0o755)
        for gate, tag in ((LOOK, "v1.1.0"), ("exit 1", "v1.0.0")):
            with self.subTest(gate=gate), mock.patch.dict(os.environ, PATH=tools + os.pathsep + os.environ["PATH"]):
                self.consumers.clear()
                root = self.fonts(gate=gate)
                os.rename(os.path.join(root, "venv/bin/pip"), os.path.join(root, "venv/bin/python"))
                self.assertEqual(self.move().returncode == 0, tag == "v1.1.0")
                self.assertEqual(self.installed(root), self.sha[tag])
                self.assertEqual(self.requirements(root), REQ % {"tag": tag, "commit": self.sha[tag]})
                runs = [run.replace("--force-reinstall", "--reinstall") for t in dict.fromkeys(("v1.1.0", tag)) for run in self.runs_for(t)]
                self.assertEqual(self.pip_runs(root), runs)

    def test_a_failed_install_puts_back_the_file_and_the_package(self):
        root = self.fonts()
        write(os.path.join(root, ".git/pip-fail"), self.sha["v1.1.0"] + "\n")
        head = self.head(root)
        proc = self.move()
        self.assertBlocks(proc)
        self.assertFalse(os.path.exists(os.path.join(root, ".git/verify-installed")))  # the gate never ran
        self.assert_put_back(root, head)

    def test_a_failed_gate_puts_back_the_file_and_the_package(self):
        root = self.fonts(gate="exit 1")
        head = self.head(root)
        self.assertBlocks(self.move())
        self.assert_put_back(root, head)

    def test_a_stopped_run_puts_back_the_file_and_the_package(self):
        root = self.fonts(gate="echo x > .git/gate-started; exec sleep 300")
        head = self.head(root)
        proc = self.roll_started(None, "--apply", pins={self.PKG: "v1.1.0"}, env={"TYPEFACE_PRODUCTION_PATH": self.pkg})
        wait_until(self, lambda: os.path.isfile(os.path.join(root, ".git/gate-started")), "the gate to start")
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=60)
        self.assert_put_back(root, head)

    def test_a_package_that_cannot_be_put_back_is_reported_with_the_commands(self):
        root = self.fonts()
        write(os.path.join(root, ".git/pip-fail"), "%s\n%s\n" % (self.sha["v1.0.0"], self.sha["v1.1.0"]))
        head = self.head(root)
        proc = self.move()
        self.assertBlocks(proc)
        self.assertIn("cannot install the old typeface-production again", proc.stdout)
        self.assertIn("venv/bin/pip install --no-deps --force-reinstall 'typeface-production[checks] @ ", proc.stdout)
        self.assertIn("then venv/bin/pip install -r requirements.txt", proc.stdout)
        self.assertUntouched(root, head)

    def test_a_move_that_waits_but_cannot_be_put_back_needs_a_look(self):
        """A version bump is a wait, which passes; a venv left on the new release must not pass."""
        for stuck in (False, True):
            with self.subTest(stuck=stuck):
                self.consumers.clear()
                root = self.fonts()
                write(os.path.join(root, ".git/info/exclude"), "venv/\nnode_modules/\nscripts/\n")
                write(os.path.join(root, "scripts/commit-checks"), "#!/bin/sh\necho 'bump the version'\nexit 1\n", 0o755)
                if stuck:
                    write(os.path.join(root, ".git/pip-fail"), self.sha["v1.0.0"] + "\n")
                proc = self.move()
                if stuck:
                    self.assertBlocks(proc)
                    self.assertIn("BLOCKED", proc.stdout)
                    self.assertIn("cannot install the old typeface-production again", proc.stdout)
                else:
                    self.assertPasses(proc)
                    self.assertIn("WAITS", proc.stdout)
                    self.assertEqual(self.installed(root), self.sha["v1.0.0"])

    def test_a_dead_runs_record_puts_back_the_package_too(self):
        root = self.fonts()
        head = self.head(root)
        self.assertPasses(self.move())  # one unpushed commit, as a run killed after committing leaves it
        os.unlink(os.path.join(root, ".git/pip-runs"))
        record = {"format": 1, "start": head, "default": "main", "collab": False, "files": ["requirements.txt"],
                  "subjects": ["build: pin typeface-production at v1.1.0"], "pid": 2 ** 22 + 1, "started": 0,
                  "reinstall": [[self.PKG, "requirements.txt"]]}
        write(os.path.join(root, ".git/commit-checks-roll-out.json"), json.dumps(record))
        proc = self.move()
        self.assertPasses(proc)
        self.assertIn("RESTORED", proc.stdout)
        self.assertEqual(self.pip_runs(root), self.runs_for("v1.0.0") + self.runs_for("v1.1.0"))

    def test_a_run_that_stopped_before_this_pin_installs_nothing_again(self):
        for touched, runs in (([], []), (["requirements.txt"], self.runs_for("v1.0.0"))):
            with self.subTest(touched=touched):
                self.consumers.clear()
                root = self.fonts()
                record = {"format": 1, "start": self.head(root), "default": "main", "collab": False, "files": ["requirements.txt"],
                          "touched": touched, "subjects": [], "pid": 2 ** 22 + 1, "started": 0,
                          "reinstall": [[self.PKG, "requirements.txt"]]}
                write(os.path.join(root, ".git/commit-checks-roll-out.json"), json.dumps(record))
                proc = self.move()
                self.assertPasses(proc)
                self.assertIn("RESTORED", proc.stdout)
                self.assertEqual(self.pip_runs(root), runs + self.runs_for("v1.1.0"))

    def test_a_record_with_an_unreadable_reinstall_list_is_left_alone(self):
        root = self.fonts()
        head = self.head(root)
        for bad in ("x", [["nope", "requirements.txt"]], [[self.PKG]]):
            with self.subTest(bad=bad):
                record = {"format": 1, "start": head, "default": "main", "collab": False, "files": ["requirements.txt"],
                          "subjects": [], "pid": 2 ** 22 + 1, "started": 0, "reinstall": bad}
                write(os.path.join(root, ".git/commit-checks-roll-out.json"), json.dumps(record))
                proc = self.move()
                self.assertBlocks(proc)
                self.assertIn("cannot be read", proc.stdout)
                self.assertEqual(self.pip_runs(root), [])


class TestRenamedPackage(PinTypeBase):
    OLD = "ai-output-evals"

    def evals(self, packages, **extra):
        return self.app("evals-app", {"scripts/eval.sh": SHELL % {"tag": "v1.0.0", "commit": self.sha["v1.0.0"]}},
                        packages, **extra)

    def test_a_list_that_uses_the_old_name_still_moves_the_pin_and_runs_the_gate(self):
        root = self.evals([self.OLD], files={self.OLD: "scripts/eval.sh"}, checks={self.OLD: ["sh", "-c", "echo x > .git/check-ran"]})
        write(os.path.join(self.tmp, "gate.py"), "open('gate-ran', 'w').close()\n"
              "print('{\"evals-app\": {\"decision\": \"go\", \"reason\": \"ok\"}}')\n")
        lst = self.write_list({"gates": {self.OLD: [sys.executable, "gate.py"]}})
        proc = self.roll(None, "--apply", list_path=lst, pins={"model-works": "v1.1.0"})
        self.assertPasses(proc)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "gate-ran")))
        self.assertIn(self.sha["v1.1.0"], read(os.path.join(root, "scripts/eval.sh")))
        self.assertTrue(os.path.exists(os.path.join(root, ".git/check-ran")))

    def test_a_table_that_holds_both_names_is_refused(self):
        self.evals(["model-works"], files={"model-works": "scripts/eval.sh"})
        entry = self.consumers[-1]
        for key, value in (("files", "scripts/eval.sh"), ("checks", ["true"]), ("gates", ["true"]), ("packages", None)):
            with self.subTest(key):
                before = dict(entry)
                extra = {}
                if key == "gates":
                    extra = {"gates": {self.OLD: value, "model-works": value}}
                elif key == "packages":
                    entry["packages"] = [self.OLD, "model-works"]
                else:
                    entry[key] = {self.OLD: value, "model-works": value}
                self.assertErrors(self.pins("model-works", extra=extra), "twice")
                entry.clear()
                entry.update(before)

    def test_the_old_name_is_not_accepted_on_the_command_line(self):
        self.evals([self.OLD], files={self.OLD: "scripts/eval.sh"})
        self.assertErrors(self.go(self.OLD, "v1.1.0"), "model-works")


class TestListKeys(PinTypeBase):
    def check(self, mutate, text=None, ok=False):
        self.consumers.clear()
        root = self.app("alpha", {"Package.swift": manifest("markdown-engine", 'exact: "1.0.0"')}, ["markdown-engine"])
        entry = self.consumers[-1]
        extra = {}
        mutate(entry, extra)
        proc = self.pins("markdown-engine", extra=extra)
        if ok:
            self.assertPasses(proc)
        else:
            self.assertErrors(proc, text)
        return root

    def test_checks(self):
        self.check(lambda e, x: e.update(checks={"markdown-engine": ["./scripts/quick.sh", "arg"]}), ok=True)
        self.check(lambda e, x: e.update(checks={"markdown-engine": []}), "checks command")
        self.check(lambda e, x: e.update(checks={"markdown-engine": "make"}), "checks command")
        self.check(lambda e, x: e.update(checks={"markdown-engine": ["ok", 3]}), "checks command")
        self.check(lambda e, x: e.update(checks={"nope": ["x"]}), "unknown package")

    def test_a_merged_package_name_is_unknown(self):
        """apple-app-support and apple-test-support were merged into apple-dev-support; a list that still names one fails closed."""
        for old in MERGED_NAMES:
            with self.subTest(old=old):
                self.check(lambda e, x: e.update(packages=[old]), "unknown package")
                self.consumers.clear()
                self.app("beta", {"Package.swift": manifest("markdown-engine", 'exact: "1.0.0"')}, [old])
                proc = self.roll(None, pins={"markdown-engine": "v1.1.0"}, env={"MARKDOWN_ENGINE_PATH": self.pkg})
                self.assertErrors(proc, "unknown package")
                self.consumers.clear()

    def test_a_merged_package_name_is_a_usage_error_that_lists_the_known_names(self):
        self.app("alpha", {"Package.swift": manifest("markdown-engine", 'exact: "1.0.0"')}, ["markdown-engine"])
        for old in MERGED_NAMES:
            with self.subTest(old=old):
                proc = self.go(old, "v1.0.0")
                self.assertErrors(proc, "apple-dev-support")
                self.assertNotIn(old, proc.stderr.split("error:", 1)[-1].split("one of:", 1)[-1])
                proc = self.pins(old)
                self.assertErrors(proc, "needs one of")
                self.assertIn("apple-dev-support", proc.stderr)
                self.assertNotIn(old, proc.stderr.split("needs one of", 1)[-1])

    def test_files(self):
        self.check(lambda e, x: e.update(files={"model-works": "scripts/eval.sh"}), ok=True)
        self.check(lambda e, x: e.update(files={"nope": "a.sh"}), "unknown package")
        self.check(lambda e, x: e.update(files={"model-works": "/etc/eval.sh"}), "relative path")
        self.check(lambda e, x: e.update(files={"model-works": "../eval.sh"}), "relative path")
        self.check(lambda e, x: e.update(files={"model-works": "a/../../eval.sh"}), "relative path")
        self.check(lambda e, x: e.update(files={"model-works": ""}), "relative path")
        self.check(lambda e, x: e.update(files={"model-works": 4}), "relative path")
        self.check(lambda e, x: e.update(files=["scripts/eval.sh"]), "files must be an object")

    def test_library(self):
        self.check(lambda e, x: e.update(library=True), ok=True)
        self.check(lambda e, x: e.update(library="yes"), "library must be true or false")

    def test_scan_skip(self):
        os.makedirs(os.path.join(self.tmp, "repos"))
        self.check(lambda e, x: x.update(scanRoot="repos", scanSkip=["private"]), ok=True)
        self.check(lambda e, x: x.update(scanRoot="repos", scanSkip="private"), "scanSkip")
        self.check(lambda e, x: x.update(scanRoot="repos", scanSkip=[3]), "scanSkip")
        self.check(lambda e, x: x.update(scanRoot="repos", scanSkip=["/abs"]), "scanSkip")
        self.check(lambda e, x: x.update(scanRoot="repos", scanSkip=["../elsewhere"]), "scanSkip")
        self.check(lambda e, x: x.update(scanRoot="repos", scanSkip=["a/../../x"]), "scanSkip")
        self.check(lambda e, x: x.update(scanRoot="repos", scanSkip=[""]), "scanSkip")
        self.check(lambda e, x: x.update(scanSkip=["private"]), "scanSkip needs a scanRoot")

    def test_scan_skip_hides_a_repository_from_the_unlisted_scan(self):
        for folder in ("open", "private"):
            repo = os.path.join(self.tmp, "repos", folder, "hidden-app")
            os.makedirs(repo)
            git(repo, "init", "-q", "-b", "main")
            write(os.path.join(repo, "Package.swift"), manifest("markdown-engine", 'exact: "1.0.0"'))
            git(repo, "add", "-A")
            git(repo, "-c", "user.email=1+t@users.noreply.github.com", "-c", "user.name=T", "commit", "-q", "-m", "chore: start")
        self.app("alpha", {"Package.swift": manifest("markdown-engine", 'exact: "1.0.0"')}, ["markdown-engine"])
        both = self.pins("markdown-engine", extra={"scanRoot": "repos"}).stdout
        self.assertIn("UNLISTED", both)
        self.assertIn(os.path.join("private", "hidden-app"), both)
        skipped = self.pins("markdown-engine", extra={"scanRoot": "repos", "scanSkip": ["private"]}).stdout
        self.assertIn(os.path.join("open", "hidden-app"), skipped)
        self.assertNotIn(os.path.join("private", "hidden-app"), skipped)
        # roll-out honors the same list: the skipped repository does not make the run exit 1
        argv = [sys.executable, "-m", "commit_checks", "roll-out", "--list", self.write_list({"scanRoot": "repos", "scanSkip": ["private", "open"]}),
                "--pin", "markdown-engine=v1.0.0"]
        proc = subprocess.run(argv, cwd=self.tmp, capture_output=True, text=True, errors="replace",
                              env=env_for(extra={"MARKDOWN_ENGINE_PATH": self.pkg}))
        self.assertPasses(proc)
        self.assertNotIn("UNLISTED", proc.stdout)
