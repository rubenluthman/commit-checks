"""roll-out pin types for Judarn: npm, a Swift manifest, an Xcode project. Fixtures only; npm is a stub."""
import json
import os
import subprocess
import sys

from support import env_for
from test_rollout import RollOutBase, git, read, write

NPM_STUB = """#!/bin/sh
echo "$@" >> "$NPM_LOG"
if [ "$1" = view ]; then
  case "$NPM_PUBLISHED" in *"${2##*@}"*) echo "${2##*@}"; exit 0;; esac
  exit 1
fi
if [ "$1" = ci ]; then
  [ -n "$NPM_MARKER" ] && { rm -rf node_modules; mkdir node_modules; }
  [ -n "$NPM_CI_FAIL" ] && { echo "ci boom" >&2; exit 1; }
  [ -n "$NPM_MARKER" ] && echo new > node_modules/marker
  touch .git/npm-ci-done
  exit 0
fi
for last; do :; done
v="${last##*@}"
printf '{\\n  "packages": {\\n    "node_modules/@judarn/ui": {\\n      "version": "%s"\\n    }\\n  }\\n}\\n' "$v" > package-lock.json
"""
PACKAGE_JSON = '{\n  "name": "app",\n  "dependencies": {\n    "@judarn/ui": "%s",\n    "other": "1.2.3"\n  }\n}\n'
LOCK = '{\n  "packages": {\n    "node_modules/@judarn/ui": {\n      "version": "%s"\n    }\n  }\n}\n'
MANIFEST = ('// swift-tools-version: 6.0\nimport PackageDescription\nlet package = Package(\n  name: "App",\n  dependencies: [\n'
            '    // pinned\n    .package(url: "https://github.com/acme/judarn", %s),\n'
            '    .package(url: "https://github.com/acme/other.git", exact: "1.0.0")\n  ]\n)\n')
RESOLVED = ('{\n  "originHash" : "abc",\n  "pins" : [\n    {\n      "identity" : "judarn",\n      "kind" : "remoteSourceControl",\n'
            '      "location" : "https://github.com/acme/judarn",\n      "state" : {\n        "revision" : "%s",\n        "version" : "%s"\n      }\n    },\n'
            '    {\n      "identity" : "other",\n      "kind" : "remoteSourceControl",\n      "location" : "https://github.com/acme/other.git",\n'
            '      "state" : {\n        "revision" : "1111111111111111111111111111111111111111",\n        "version" : "1.0.0"\n      }\n    }\n  ],\n  "version" : 3\n}\n')
XCPROJ = ('{\n  "packages": [\n    {\n      "kind": "remote",\n      "repository": "https://github.com/acme/other",\n      "version": {\n        "up-to-next-major-version": "1.4.0",\n      },\n'
          '    }, {\n      "kind": "remote",\n      "repository": "https://github.com/acme/judarn",\n      "version": {\n%s      },\n    }, {\n      "kind": "local",\n      "path": "Packages/Core",\n    },\n  ],\n}\n')
RANGE = '        "version-range-min": "%s",\n        "version-range-max": "%s",\n'
PBX = ('\t\tAB12 /* XCRemoteSwiftPackageReference "judarn" */ = {\n\t\t\tisa = XCRemoteSwiftPackageReference;\n\t\t\trepositoryURL = "https://github.com/acme/judarn";\n'
       '\t\t\trequirement = {\n\t\t\t\tkind = %s;\n\t\t\t\tversion = %s;\n\t\t\t};\n\t\t};\n')
XC_RESOLVED = "App.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"


class JudarnBase(RollOutBase):
    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, "bin")
        write(os.path.join(self.bin, "npm"), NPM_STUB, 0o755)
        self.log = os.path.join(self.tmp, "npm.log")
        self.sha = {t: self.tag_commit(t) for t in ("v1.0.0", "v1.0.1", "v1.1.0")}

    def app(self, name, files):
        root = self.make_consumer(name, checks=False, packages=["judarn"])
        for rel, text in files.items():
            write(os.path.join(root, rel), text)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "chore: add pins")
        git(root, "push", "-q", "origin", "main")
        return root

    def go(self, kind, tag, *flags, published="1.0.1 1.1.0", extra=None):
        env = {"JUDARN_PATH": self.pkg, "NPM_LOG": self.log, "NPM_PUBLISHED": published,
               "PATH": self.bin + os.pathsep + os.environ["PATH"]}
        env.update(extra or {})
        return self.roll(None, *flags, pins={kind: tag}, env=env)


class TestNpmPin(JudarnBase):
    def files(self, v="1.0.0", lock=True):
        out = {"package.json": PACKAGE_JSON % v}
        if lock:
            out["package-lock.json"] = LOCK % v
        return out

    def test_moves_package_json_and_lets_npm_make_the_lock(self):
        root = self.app("web", self.files())
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertEqual(read(os.path.join(root, "package.json")), PACKAGE_JSON % "1.1.0")
        self.assertIn("1.1.0", read(os.path.join(root, "package-lock.json")))
        self.assertEqual(git(root, "log", "-1", "--format=%s"), "build: pin Judarn at v1.1.0")
        self.assertEqual(git(root, "status", "--porcelain"), "")
        self.assertIn("install --package-lock-only --save-exact --ignore-scripts @judarn/ui@1.1.0", read(self.log))

    def test_dry_run_edits_nothing_and_does_not_run_install(self):
        root = self.app("web", self.files())
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0")
        self.assertPasses(proc)
        self.assertIn("WOULD UPDATE", proc.stdout)
        self.assertUntouched(root, head)
        self.assertNotIn("install", read(self.log))

    def test_unpublished_version_edits_nothing(self):
        root = self.app("web", self.files())
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0", "--apply", published="1.0.1")
        self.assertBlocks(proc)
        self.assertIn("BLOCKED", proc.stdout)
        self.assertIn("not published on npm", proc.stdout)
        self.assertUntouched(root, head)
        self.assertNotIn("install", read(self.log))

    def test_current(self):
        root = self.app("web", self.files("1.1.0"))
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertIn("CURRENT", proc.stdout)
        self.assertUntouched(root, head)

    def test_current_without_a_lockfile(self):
        root = self.app("web", self.files("1.1.0", lock=False))
        head = self.head(root)
        for flags in ((), ("--apply",)):
            proc = self.go("judarn", "v1.1.0", *flags)
            self.assertPasses(proc)
            self.assertIn("CURRENT", proc.stdout)
            self.assertUntouched(root, head)

    def test_range_is_noted_never_edited(self):
        root = self.app("web", {"package.json": PACKAGE_JSON % "^1.0.0"})
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertBlocks(proc)
        self.assertIn("MANUAL", proc.stdout)
        self.assertIn("not an exact version", proc.stdout)
        self.assertUntouched(root, head)

    def test_local_path_is_noted_never_edited(self):
        root = self.app("web", {"package.json": PACKAGE_JSON % "file:../judarn/platforms/web"})
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertIn("LOCAL", proc.stdout)
        self.assertUntouched(root, head)

    def test_failing_npm_restores_files(self):
        root = self.app("web", self.files())
        head = self.head(root)
        write(os.path.join(self.bin, "npm"), '#!/bin/sh\nif [ "$1" = view ]; then echo 1.1.0; exit 0; fi\necho boom >&2\nexit 1\n', 0o755)
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertBlocks(proc)
        self.assertIn("BLOCKED", proc.stdout)
        self.assertUntouched(root, head)

    def test_another_change_to_the_lockfile_is_never_committed_under_the_pins_name(self):
        """The version in it is right, so only a comparison of the whole file sees it."""
        edit = "#!/bin/sh\necho >> package-lock.json\n"
        for name, where in (("verify", "scripts/verify_commit.sh"), ("hook", ".git/hooks/pre-commit")):
            with self.subTest(name):
                files = self.files()
                if name == "verify":
                    files[where] = edit
                root = self.app(name, files)
                if name == "verify":
                    os.chmod(os.path.join(root, where), 0o755)
                    git(root, "commit", "-q", "-am", "chore: mode")
                    git(root, "push", "-q", "origin", "main")
                else:
                    write(os.path.join(root, where), edit + "git add package-lock.json\n", 0o755)
                head = self.head(root)
                proc = self.go("judarn", "v1.1.0", "--apply", "--push", "--only", name)
                self.assertBlocks(proc)
                self.assertIn("package-lock.json was edited during the run and is left as it is", proc.stdout)
                self.assertEqual((self.head(root), git(root, "rev-parse", "origin/main")), (head, head))
                self.assertEqual(git(root, "status", "--porcelain"), "M package-lock.json")

    GATE_AFTER_CI = "#!/bin/sh\ntest -f .git/npm-ci-done || { echo 'gate ran before npm ci'; exit 1; }\n"

    def test_install_from_the_lock_runs_before_the_gate(self):
        root = self.app("web", self.files())
        write(os.path.join(root, "scripts/verify_commit.sh"), self.GATE_AFTER_CI, 0o755)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "chore: gate")
        git(root, "push", "-q", "origin", "main")
        self.assertPasses(self.go("judarn", "v1.1.0", "--apply"))
        calls = read(self.log).splitlines()
        self.assertIn("ci --no-audit --no-fund", calls)
        self.assertLess(next(i for i, c in enumerate(calls) if c.startswith("install")), calls.index("ci --no-audit --no-fund"))

    def test_no_install_in_a_dry_run_or_for_a_current_pin(self):
        self.app("web", self.files())
        self.app("fresh", self.files("1.1.0"))
        self.assertPasses(self.go("judarn", "v1.1.0"))
        self.assertNotIn(" ci ", " " + (read(self.log) if os.path.exists(self.log) else ""))
        self.assertPasses(self.go("judarn", "v1.1.0", "--apply"))
        self.assertEqual(read(self.log).count("ci --no-audit"), 1)  # web only; fresh was current

    def test_failing_install_holds_the_consumer(self):
        root = self.app("web", self.files())
        write(os.path.join(root, "scripts/verify_commit.sh"), "#!/bin/sh\nexit 0\n", 0o755)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "chore: gate")
        git(root, "push", "-q", "origin", "main")
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0", "--apply", extra={"NPM_CI_FAIL": "1"})
        self.assertBlocks(proc)
        self.assertIn("npm ci --no-audit --no-fund", proc.stdout)
        self.assertIn("so the new pins were not checked", proc.stdout)
        self.assertUntouched(root, head)

    def test_swift_pin_runs_no_install(self):
        self.app("swiftapp", {"Package.swift": MANIFEST % 'exact: "1.0.0"', "Package.resolved": RESOLVED % (self.sha["v1.0.0"], "1.0.0")})
        self.assertPasses(self.go("judarn", "v1.1.0", "--apply"))
        self.assertFalse(os.path.exists(self.log) and " ci " in " " + read(self.log))

    def test_no_package_json_entry_is_listed_but_not_found(self):
        self.app("web", {"package.json": '{"dependencies": {"other": "1.0.0"}}\n'})
        out = self.go("judarn", "v1.1.0").stdout
        self.assertIn("listed as loading judarn, but no pin found", out)
        self.assertNotIn("SKIPPED", out)


class TestNodeModulesPutBack(JudarnBase):
    """A roll-out that undoes itself after `npm ci` leaves the consumer's old node_modules, not the new one."""
    CHECK = ""
    GATE_FAILS = "#!/bin/sh\nexit 1\n"

    def web(self, gate=None, old=True):
        files = {"package.json": PACKAGE_JSON % "1.0.0", "package-lock.json": LOCK % "1.0.0", ".gitignore": "node_modules\n"}
        if gate is not None:
            files["scripts/verify_commit.sh"] = gate
        root = self.app("web", files)
        if gate is not None:
            os.chmod(os.path.join(root, "scripts/verify_commit.sh"), 0o755)
            git(root, "commit", "-q", "-am", "chore: gate mode")
            git(root, "push", "-q", "origin", "main")
        if old:
            write(os.path.join(root, "node_modules/marker"), "old\n")
        return root

    def aside(self, root):
        return os.path.join(root, ".git", "commit-checks-node_modules")

    def marker(self, root):
        path = os.path.join(root, "node_modules/marker")
        return read(path).strip() if os.path.exists(path) else None

    def run_it(self, **extra):
        return self.go("judarn", "v1.1.0", "--apply", extra=dict({"NPM_MARKER": "1"}, **extra))

    def test_a_failed_npm_ci_leaves_the_old_node_modules(self):
        root = self.web(gate="#!/bin/sh\nexit 0\n")
        self.assertBlocks(self.run_it(NPM_CI_FAIL="1"))
        self.assertEqual(self.marker(root), "old")
        self.assertFalse(os.path.exists(self.aside(root)))
        self.assertFalse(os.path.exists(os.path.join(root, ".git", "commit-checks-roll-out.json")))

    def test_a_failing_gate_after_a_good_install_leaves_the_old_node_modules(self):
        root = self.web(gate=self.GATE_FAILS)
        self.assertBlocks(self.run_it())
        self.assertEqual(self.marker(root), "old")
        self.assertFalse(os.path.exists(self.aside(root)))

    def test_success_keeps_the_new_node_modules_and_deletes_the_copy(self):
        root = self.web(gate="#!/bin/sh\nexit 0\n")
        self.assertPasses(self.run_it())
        self.assertEqual(self.marker(root), "new")
        self.assertFalse(os.path.exists(self.aside(root)))

    def test_a_consumer_without_node_modules_has_none_after_a_failure(self):
        root = self.web(gate=self.GATE_FAILS, old=False)
        self.assertBlocks(self.run_it())
        self.assertFalse(os.path.exists(os.path.join(root, "node_modules")))
        self.assertFalse(os.path.exists(self.aside(root)))

    def test_a_copy_left_from_an_earlier_run_is_not_deleted(self):
        root = self.web(gate="#!/bin/sh\nexit 0\n")
        write(os.path.join(self.aside(root), "marker"), "stale\n")
        proc = self.run_it()
        self.assertBlocks(proc)
        self.assertIn("is left from an earlier run", proc.stdout)
        self.assertEqual(read(os.path.join(self.aside(root), "marker")).strip(), "stale")
        self.assertEqual(self.marker(root), "old")
        self.assertFalse(os.path.exists(self.log) and " ci " in " " + read(self.log))

    def test_a_restore_that_cannot_finish_warns_and_keeps_the_record(self):
        # A read-only node_modules/marker folder: removing the new install fails, so the old copy cannot go back.
        root = self.web(gate="#!/bin/sh\nchmod 555 node_modules\nexit 1\n")
        self.addCleanup(lambda: os.path.isdir(os.path.join(root, "node_modules")) and os.chmod(os.path.join(root, "node_modules"), 0o755))
        proc = self.run_it()
        self.assertBlocks(proc)
        self.assertIn("WARNING: node_modules is in an unknown state; run npm ci", proc.stdout)
        self.assertTrue(os.path.exists(os.path.join(root, ".git", "commit-checks-roll-out.json")))
        self.assertTrue(os.path.exists(self.aside(root)))

    def test_a_swift_pin_never_touches_node_modules(self):
        root = self.app("swiftapp", {"Package.swift": MANIFEST % 'exact: "1.0.0"', "Package.resolved": RESOLVED % (self.sha["v1.0.0"], "1.0.0"),
                                     ".gitignore": "node_modules\n"})
        write(os.path.join(root, "node_modules/marker"), "old\n")
        self.assertPasses(self.run_it())
        self.assertEqual(self.marker(root), "old")
        self.assertFalse(os.path.exists(self.aside(root)))


class TestSwiftManifestPin(JudarnBase):
    def files(self, ref='exact: "1.0.0"', v="1.0.0"):
        return {"Package.swift": MANIFEST % ref, "Package.resolved": RESOLVED % (self.sha["v" + v], v)}

    def test_moves_exact_and_resolved(self):
        root = self.app("swiftapp", self.files())
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertEqual(read(os.path.join(root, "Package.swift")), MANIFEST % 'exact: "1.1.0"')
        self.assertEqual(read(os.path.join(root, "Package.resolved")), RESOLVED % (self.sha["v1.1.0"], "1.1.0"))
        self.assertEqual(git(root, "log", "-1", "--format=%s"), "build: pin Judarn at v1.1.0")
        self.assertEqual(sorted(git(root, "show", "--name-only", "--format=", "HEAD").splitlines()), ["Package.resolved", "Package.swift"])

    def test_dot_exact_form(self):
        root = self.app("swiftapp", self.files('.exact("1.0.0")'))
        self.assertPasses(self.go("judarn", "v1.0.1", "--apply"))
        self.assertIn('.exact("1.0.1")', read(os.path.join(root, "Package.swift")))

    def test_other_packages_untouched(self):
        root = self.app("swiftapp", self.files())
        self.go("judarn", "v1.1.0", "--apply")
        self.assertIn('other.git", exact: "1.0.0"', read(os.path.join(root, "Package.swift")))
        self.assertIn('"revision" : "1111111111111111111111111111111111111111"', read(os.path.join(root, "Package.resolved")))

    def test_missing_resolved_is_noted(self):
        root = self.app("swiftapp", {"Package.swift": MANIFEST % 'exact: "1.0.0"'})
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertIn("Package.resolved is missing", proc.stdout)
        self.assertIn('"1.1.0"', read(os.path.join(root, "Package.swift")))

    def test_range_is_noted_never_edited(self):
        root = self.app("swiftapp", self.files('from: "1.0.0"'))
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertBlocks(proc)
        self.assertIn("MANUAL", proc.stdout)
        self.assertUntouched(root, head)

    def test_local_path_is_noted_never_edited(self):
        local = MANIFEST.replace('.package(url: "https://github.com/acme/judarn", %s)', '.package(path: "../../Packages/judarn")')
        root = self.app("swiftapp", {"Package.swift": local})
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertIn("LOCAL", proc.stdout)
        self.assertUntouched(root, head)

    def test_current(self):
        root = self.app("swiftapp", self.files('exact: "1.1.0"', "1.1.0"))
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertIn("CURRENT", proc.stdout)
        self.assertUntouched(root, head)

    def test_unbalanced_manifest_is_manual_with_the_file_named(self):
        self.app("swiftapp", {"Package.swift": '.package(url: "https://github.com/acme/judarn", exact: "1.0.0"\n'})
        out = self.go("judarn", "v1.1.0").stdout
        self.assertIn("MANUAL", out)
        self.assertIn("Package.swift", out)
        self.assertNotIn("SKIPPED", out)


class TestXcodeProjectPin(JudarnBase):
    def files(self, ref=None, v="1.0.0"):
        ref = ref or RANGE % (v, "1.0.1")
        return {"App.xcodeproj/project.xcproj": XCPROJ % ref, XC_RESOLVED: RESOLVED % (self.sha["v" + v], v)}

    def test_moves_one_patch_range_and_resolved(self):
        root = self.app("xcodeapp", self.files())
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertEqual(read(os.path.join(root, "App.xcodeproj/project.xcproj")), XCPROJ % (RANGE % ("1.1.0", "1.1.1")))
        self.assertEqual(read(os.path.join(root, XC_RESOLVED)), RESOLVED % (self.sha["v1.1.0"], "1.1.0"))
        self.assertEqual(git(root, "log", "-1", "--format=%s"), "build: pin Judarn at v1.1.0")

    def test_wider_range_is_noted_never_edited(self):
        root = self.app("xcodeapp", self.files(RANGE % ("1.0.0", "1.2.0")))
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertBlocks(proc)
        self.assertIn("MANUAL", proc.stdout)
        self.assertUntouched(root, head)

    def test_up_to_next_major_is_noted_never_edited(self):
        root = self.app("xcodeapp", self.files('        "up-to-next-major-version": "1.0.0",\n'))
        head = self.head(root)
        self.assertBlocks(self.go("judarn", "v1.1.0", "--apply"))
        self.assertUntouched(root, head)

    def test_classic_project_file(self):
        root = self.app("xcodeapp", {"App.xcodeproj/project.pbxproj": PBX % ("exactVersion", "1.0.0"),
                                  XC_RESOLVED: RESOLVED % (self.sha["v1.0.0"], "1.0.0")})
        self.assertPasses(self.go("judarn", "v1.1.0", "--apply"))
        self.assertEqual(read(os.path.join(root, "App.xcodeproj/project.pbxproj")), PBX % ("exactVersion", "1.1.0"))

    def test_classic_up_to_next_major_is_noted(self):
        root = self.app("xcodeapp", {"App.xcodeproj/project.pbxproj": PBX % ("upToNextMajorVersion", "1.0.0")})
        head = self.head(root)
        self.assertBlocks(self.go("judarn", "v1.1.0", "--apply"))
        self.assertUntouched(root, head)

    def test_current(self):
        root = self.app("xcodeapp", self.files(v="1.1.0", ref=RANGE % ("1.1.0", "1.1.1")))
        head = self.head(root)
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertIn("CURRENT", proc.stdout)
        self.assertUntouched(root, head)

    def test_resolved_without_judarn_is_noted(self):
        files = self.files()
        files[XC_RESOLVED] = '{\n  "pins" : [],\n  "version" : 3\n}\n'
        root = self.app("xcodeapp", files)
        proc = self.go("judarn", "v1.1.0", "--apply")
        self.assertPasses(proc)
        self.assertIn("no judarn pin", proc.stdout)
        self.assertEqual(read(os.path.join(root, XC_RESOLVED)), files[XC_RESOLVED])


class TestCombined(JudarnBase):
    def test_one_pin_moves_every_form_and_skips_none(self):
        npm = self.app("web", {"package.json": PACKAGE_JSON % "1.0.0", "package-lock.json": LOCK % "1.0.0"})
        swift = self.app("swiftapp", {"Package.swift": MANIFEST % 'exact: "1.0.0"', "Package.resolved": RESOLVED % (self.sha["v1.0.0"], "1.0.0")})
        xcode = self.app("xcodeapp", {"App.xcodeproj/project.xcproj": XCPROJ % (RANGE % ("1.0.0", "1.0.1"))})
        proc = self.go("judarn", "v1.1.0")
        self.assertPasses(proc)
        self.assertEqual(proc.stdout.count("WOULD UPDATE"), 3)
        self.assertNotIn("SKIPPED", proc.stdout)

    def test_unpublished_blocks_only_the_npm_app(self):
        npm = self.app("web", {"package.json": PACKAGE_JSON % "1.0.0", "package-lock.json": LOCK % "1.0.0"})
        swift = self.app("swiftapp", {"Package.swift": MANIFEST % 'exact: "1.0.0"'})
        proc = self.go("judarn", "v1.1.0", "--apply", published="1.0.1")
        self.assertBlocks(proc)
        self.assertIn("BLOCKED", proc.stdout)
        self.assertEqual(git(swift, "log", "-1", "--format=%s"), "build: pin Judarn at v1.1.0")
        self.assertEqual(read(os.path.join(npm, "package.json")), PACKAGE_JSON % "1.0.0")

    def test_a_held_npm_app_is_held_not_blocked(self):
        self.app("web", {"package.json": PACKAGE_JSON % "1.0.0", "package-lock.json": LOCK % "1.0.0"})
        write(os.path.join(self.tmp, "gate.json"), json.dumps({"web": {"decision": "hold", "reason": "visible change"}}))
        gate = os.path.join(self.tmp, "gate.py")
        write(gate, "import os, sys\nwith open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gate.json')) as fh:\n    sys.stdout.write(fh.read())\n")
        lst = self.write_list({"gates": {"judarn": [sys.executable, gate, "gate.json", "{tag}"]}})
        env = {"JUDARN_PATH": self.pkg, "NPM_LOG": self.log, "NPM_PUBLISHED": "1.0.1",
               "PATH": self.bin + os.pathsep + os.environ["PATH"]}
        proc = self.roll(None, list_path=lst, pins={"judarn": "v1.1.0"}, env=env)
        self.assertIn("HELD", proc.stdout)
        self.assertNotIn("BLOCKED", proc.stdout)

    def test_a_repository_with_two_forms_gets_both_in_one_commit(self):
        root = self.app("both", {
            "package.json": PACKAGE_JSON % "1.0.0", "package-lock.json": LOCK % "1.0.0",
            "Package.swift": MANIFEST % 'exact: "1.0.0"', "Package.resolved": RESOLVED % (self.sha["v1.0.0"], "1.0.0")})
        self.assertPasses(self.go("judarn", "v1.1.0", "--apply"))
        self.assertEqual(git(root, "rev-list", "--count", "HEAD"), "3")  # start, pins, one new commit
        self.assertEqual(sorted(git(root, "show", "--name-only", "--format=", "HEAD").splitlines()),
                         ["Package.resolved", "Package.swift", "package-lock.json", "package.json"])


class TestLongerName(JudarnBase):
    """A Swift package whose repository name only starts with the target's name is another package."""

    LONGER = MANIFEST.replace("acme/judarn", "acme/judarn-icons")

    def test_it_keeps_its_version_when_the_target_moves_in_another_form(self):
        root = self.app("site", {"package.json": PACKAGE_JSON % "1.0.0", "package-lock.json": LOCK % "1.0.0",
                                 "Package.swift": self.LONGER % 'exact: "0.3.0"'})
        self.assertPasses(self.go("judarn", "v1.1.0", "--apply"))
        self.assertEqual(read(os.path.join(root, "package.json")), PACKAGE_JSON % "1.1.0")
        self.assertEqual(read(os.path.join(root, "Package.swift")), self.LONGER % 'exact: "0.3.0"')

    def test_it_does_not_block_the_target_in_the_same_manifest(self):
        both = MANIFEST.replace("    // pinned\n", '    .package(url: "https://github.com/acme/judarn-icons.git", exact: "0.3.0"),\n')
        root = self.app("mac", {"Package.swift": both % 'exact: "1.0.0"', "Package.resolved": RESOLVED % ("0" * 40, "1.0.0")})
        self.assertPasses(self.go("judarn", "v1.1.0", "--apply"))
        self.assertEqual(read(os.path.join(root, "Package.swift")), both % 'exact: "1.1.0"')


class TestProblemNotes(JudarnBase):
    """roll-out prints the reader's problems as `PROBLEM` notes, worded as `pins` words them, and never says one twice."""
    CHECK = ""

    def problem_lines(self, text):
        return [l.strip() for l in text.splitlines() if l.strip().startswith("PROBLEM ")]

    def pins_output(self):
        env = env_for(extra={"JUDARN_PATH": self.pkg})
        return subprocess.run([sys.executable, "-m", "commit_checks", "pins", "--list", self.write_list(), "--package", "judarn"],
                              cwd=self.tmp, capture_output=True, text=True, env=env, timeout=120).stdout

    def test_a_resolved_version_that_differs_is_a_note_equal_to_the_pins_line(self):
        self.app("swiftapp", {"Package.swift": MANIFEST % 'exact: "1.0.0"', "Package.resolved": RESOLVED % (self.sha["v1.0.1"], "1.0.1")})
        proc = self.go("judarn", "v1.1.0")
        self.assertPasses(proc)
        found = self.problem_lines(proc.stdout)
        self.assertEqual(found, ["PROBLEM resolved 1.0.1 differs from exact 1.0.0 (Package.swift)"])
        self.assertEqual(found, self.problem_lines(self.pins_output()))
        self.assertIn("    PROBLEM resolved", proc.stdout)  # a note: indented under the result line

    def test_a_repository_without_problems_prints_none(self):
        self.app("swiftapp", {"Package.swift": MANIFEST % 'exact: "1.0.0"', "Package.resolved": RESOLVED % (self.sha["v1.0.0"], "1.0.0")})
        proc = self.go("judarn", "v1.1.0")
        self.assertPasses(proc)
        self.assertEqual(self.problem_lines(proc.stdout), [])
        self.assertEqual(self.problem_lines(self.pins_output()), [])

    def test_a_local_path_has_its_note_and_no_second_line(self):
        local = MANIFEST.replace('.package(url: "https://github.com/acme/judarn", %s)', '.package(path: "../../Packages/judarn")')
        self.app("swiftapp", {"Package.swift": local})
        proc = self.go("judarn", "v1.1.0")
        self.assertIn("reaches Judarn by a local path; not edited", proc.stdout)
        self.assertEqual(self.problem_lines(proc.stdout), [])
        self.assertTrue(self.problem_lines(self.pins_output()))  # the reader does see it: the note stands for it

    def test_a_local_path_beside_a_remote_one_has_one_line(self):
        both = MANIFEST.replace('%s),', '%s),\n    .package(path: "../../Packages/judarn"),')
        self.app("swiftapp", {"Package.swift": both % 'exact: "1.0.0"'})
        proc = self.go("judarn", "v1.1.0")
        self.assertIn("reaches Judarn by a local path as well; that one is not edited", proc.stdout)
        self.assertEqual(self.problem_lines(proc.stdout), [])

    def test_an_npm_local_path_has_its_note_and_no_second_line(self):
        self.app("web", {"package.json": PACKAGE_JSON % "file:../judarn/platforms/web"})
        proc = self.go("judarn", "v1.1.0")
        self.assertIn("package.json reaches Judarn by a local path; not edited", proc.stdout)
        self.assertEqual(self.problem_lines(proc.stdout), [])

    def test_an_npm_range_has_its_note_and_no_second_line(self):
        self.app("web", {"package.json": PACKAGE_JSON % "^1.0.0"})
        proc = self.go("judarn", "v1.1.0")
        self.assertIn('range "^1.0.0" in package.json, not an exact version; edit it by hand', proc.stdout)
        self.assertEqual(self.problem_lines(proc.stdout), [])
