import os
import shutil
import subprocess
import tempfile

from commit_checks import checks
from commit_checks.repochecks import has_main_shape, wrap_verify_script
from support import Base, PKG, env_for

HOOKS = ("pre-commit", "commit-msg", "pre-push")
MARKER = "# --- repository checks ---"


def rule(glob=None, trigger="glob", key="glob"):
    text = "---\ntrigger: %s\n" % trigger
    if glob is not None:
        text += '%s: "%s"\n' % (key, glob)
    return text + "---\nBody mentions trigger: glob and glob: nothing.\n"


class RuleGlobTests(Base):
    CHECK = "rule-globs"

    def test_an_orphaned_glob_fails(self):
        r = self.repo()
        r.stage(".agents/rules/swift.md", rule("Sources/**/*.swift"))
        r.stage("README.md", "# X\n")
        self.assertBlocks(r.run("verify"), "matches no tracked file")
        self.assertBlocks(r.run("pre-commit"), "rule-globs")

    def test_a_matching_glob_passes(self):
        r = self.repo()
        r.stage(".agents/rules/swift.md", rule("*.swift"))
        r.stage("Sources/App/View.swift", "x\n")
        self.assertPasses(r.run("verify"))

    def test_a_brace_glob_that_matches_passes(self):
        r = self.repo()
        r.stage(".agents/rules/web.md", rule("src/*.{ts,tsx}"))
        r.stage("src/App.tsx", "x\n")
        self.assertPasses(r.run("verify"))

    def test_a_brace_glob_where_no_option_matches_fails(self):
        r = self.repo()
        r.stage(".agents/rules/web.md", rule("src/*.{ts,tsx}"))
        r.stage("src/App.js", "x\n")
        self.assertBlocks(r.run("verify"), "web.md")

    def test_a_rule_without_a_glob_trigger_is_ignored(self):
        r = self.repo()
        r.stage(".agents/rules/always.md", rule("nothing/*.zzz", trigger="always_on"))
        self.assertPasses(r.run("verify"))

    def test_the_word_glob_in_the_body_does_not_make_a_rule_scoped(self):
        r = self.repo()
        r.stage(".agents/rules/note.md", "---\ntrigger: always_on\n---\ntrigger: glob\nglob: nothing/*.zzz\n")
        self.assertPasses(r.run("verify"))

    def test_trigger_glob_without_a_pattern_fails(self):
        r = self.repo()
        r.stage(".agents/rules/bad.md", rule(None))
        self.assertBlocks(r.run("verify"), "no pattern is set")

    def _passes(self, glob, path, key="glob"):
        r = self.repo()
        r.stage(".agents/rules/x.md", rule(glob, key=key))
        r.stage(path, "x\n")
        self.assertPasses(r.run("verify"))

    def _fails(self, glob, path, key="glob"):
        r = self.repo()
        r.stage(".agents/rules/x.md", rule(glob, key=key))
        r.stage(path, "x\n")
        self.assertBlocks(r.run("verify"), "matches no tracked file")

    def test_double_star_matches_zero_folders(self):
        self._passes("Sources/**/*.swift", "Sources/View.swift")

    def test_double_star_matches_many_folders(self):
        self._passes("Sources/**/*.swift", "Sources/A/B/View.swift")

    def test_a_relative_glob_matches_from_the_root(self):
        self._fails("src/*.tsx", "legacy/src/App.tsx")

    def test_a_comma_list_matches_any_item(self):
        self._passes("*.ts, *.tsx", "web/App.tsx", key="globs")

    def test_a_comma_list_with_no_match_fails(self):
        self._fails("*.ts, *.tsx", "web/App.js", key="globs")

    def test_the_globs_key_is_read(self):
        r = self.repo()
        r.stage(".agents/rules/x.md", rule("*.swift", key="globs"))
        r.stage("A.swift", "x\n")
        res = r.run("verify")
        self.assertNotIn("no pattern", res.stdout + res.stderr)
        self.assertPasses(res)

    def test_a_brace_group_inside_a_folder_pattern(self):
        self._passes("src/*.{ts,tsx}", "src/App.ts")

    def test_a_brace_group_in_a_double_star_name(self):
        self._passes("**/*{Alpha,Beta}*.swift", "App/Views/BetaView.swift")

    def test_double_star_prefix_matches_a_root_file(self):
        self._passes("**/data_def.json", "data_def.json")

    def test_a_trailing_slash_matches_everything_under_the_folder(self):
        self._passes("scripts/", "scripts/a.sh")

    def test_a_trailing_slash_matches_from_the_root(self):
        self._fails("scripts/", "tools/scripts/a.sh")

    def test_a_brace_list_of_paths(self):
        self._passes("{CHANGELOG.md,App.xcodeproj/**,scripts/**}", "App.xcodeproj/project.pbxproj")

    def test_no_rules_folder_means_no_check(self):
        r = self.repo()
        r.stage("a.txt", "x\n")
        self.assertPasses(r.run("verify"))


class SwiftFilenameTests(Base):
    CHECK = "swift-filenames"

    def test_a_lower_case_name_fails(self):
        r = self.repo()
        r.stage("App/helper.swift", "x\n")
        self.assertBlocks(r.run("verify"), "PascalCase")
        self.assertBlocks(r.run("pre-commit"), "helper.swift")

    def test_pascal_case_and_extension_files_pass(self):
        r = self.repo()
        r.stage("App/Helper.swift", "x\n")
        r.stage("App/String+Trim.swift", "x\n")
        self.assertPasses(r.run("verify"))

    def test_package_and_main_are_excepted(self):
        r = self.repo()
        r.stage("Package.swift", "x\n")
        r.stage("App/main.swift", "x\n")
        self.assertPasses(r.run("verify"))

    def test_an_allow_entry_with_a_reason_passes(self):
        r = self.repo(settings_extra={"allow": [{"rule": "swift-filenames", "path": "Gen/*", "reason": "generated"}]})
        r.stage("Gen/thing.swift", "x\n")
        self.assertPasses(r.run("verify"))

    def test_no_swift_files_means_no_check(self):
        r = self.repo()
        r.stage("a.txt", "x\n")
        self.assertPasses(r.run("verify"))


class BinaryMediaTests(Base):
    CHECK = "binary-media"

    def test_a_staged_video_fails(self):
        r = self.repo(settings_extra={"binary_allow": []})
        r.stage("clip.mp4", "x")
        self.assertBlocks(r.run("pre-commit"), "clip.mp4")
        self.assertBlocks(r.run("verify"), "binary-media")

    def test_an_allowed_image_passes(self):
        r = self.repo(settings_extra={"binary_allow": ["static/*.png"]})
        r.stage("static/icon.png", "x")
        self.assertPasses(r.run("pre-commit"))

    def test_an_image_outside_the_allow_list_fails(self):
        r = self.repo(settings_extra={"binary_allow": ["static/*.png"]})
        r.stage("other/icon.PNG", "x")
        self.assertBlocks(r.run("pre-commit"), "icon.PNG")

    def test_an_archive_fails(self):
        r = self.repo(settings_extra={"binary_allow": []})
        r.stage("out.tar.gz", "x")
        self.assertBlocks(r.run("pre-commit"), "out.tar.gz")

    def test_a_repository_without_the_key_is_not_checked(self):
        r = self.repo()
        r.stage("clip.mp4", "x")
        self.assertPasses(r.run("pre-commit"))

    def test_a_renamed_tracked_file_is_not_new_media(self):
        r = self.repo(settings_extra={"binary_allow": []}, commit_first=False)
        r.settings(binary_allow=None)
        r.write("a.png", "x" * 200)
        r.git("add", "a.png")
        r.commit()
        r.settings(binary_allow=[])
        r.git("mv", "a.png", "b.png")
        self.assertPasses(r.run("pre-commit"))

    def test_a_bad_key_is_an_error(self):
        r = self.repo(settings_extra={"binary_allow": "*.png"})
        r.stage("a.txt", "x\n")
        self.assertErrors(r.run("verify"), "binary_allow")


class DashesPlainTests(Base):
    CHECK = "dashes-plain"
    DASH = chr(0x2014)

    def test_an_em_dash_in_a_script_fails(self):
        r = self.repo()
        r.stage("scripts/a.sh", "# a %s b\n" % self.DASH)
        self.assertBlocks(r.run("verify"), "spaced en dash")
        self.assertBlocks(r.run("pre-commit"), "dashes-plain")

    def test_each_file_type_is_read(self):
        for name in ("a.yml", "a.yaml", "a.toml", "a.svg"):
            with self.subTest(name=name):
                r = self.repo()
                r.stage(name, "k: a %s b\n" % self.DASH)
                self.assertBlocks(r.run("verify"), name)

    def test_an_en_dash_passes(self):
        r = self.repo()
        r.stage("a.sh", "# a %s b\n" % chr(0x2013))
        self.assertPasses(r.run("verify"))

    def test_private_notes_and_other_types_are_skipped(self):
        r = self.repo()
        r.stage("docs/private/a.yml", "k: a %s b\n" % self.DASH)
        r.stage("notes.txt", "a %s b\n" % self.DASH)
        self.assertPasses(r.run("verify"))


class HookDriftTests(Base):
    CHECK = "hooks-installed"

    def _install(self, r, tweak=None):
        with open(os.path.join(PKG, "templates", "loader.py"), encoding="utf-8") as fh:
            r.write("scripts/commit-checks", fh.read())
        for hook in HOOKS:
            with open(os.path.join(PKG, "templates", "githooks", hook), encoding="utf-8") as fh:
                text = fh.read()
            text = tweak(hook, text) if tweak else text
            r.write(".githooks/" + hook, text)
            os.chmod(r.path(".githooks/" + hook), 0o755)
        os.chmod(r.path("scripts/commit-checks"), 0o755)
        r.git("config", "core.hooksPath", ".githooks")
        r.git("add", "scripts/commit-checks")

    def _repo(self):
        return self.repo(settings_extra={"self": False})

    def run_local(self, r):
        return r.run("verify", env={"CI": ""})

    def test_a_hook_that_matches_the_template_passes(self):
        r = self._repo()
        self._install(r)
        self.assertPasses(self.run_local(r))

    def test_own_lines_below_the_marker_pass(self):
        r = self._repo()
        self._install(r, lambda h, t: t + "echo own check\n")
        self.assertPasses(self.run_local(r))

    def test_a_drifted_header_fails(self):
        r = self._repo()
        self._install(r, lambda h, t: t.replace("exit 1", "exit 2", 1) if h == "pre-commit" else t)
        proc = self.run_local(r)
        self.assertBlocks(proc, ".githooks/pre-commit differs")
        self.assertNotIn(".githooks/pre-push differs", proc.stderr)

    def test_a_hook_without_the_marker_fails_and_says_how_to_fix_it(self):
        r = self._repo()
        self._install(r, lambda h, t: t.replace(MARKER + "\n", "") if h == "commit-msg" else t)
        proc = self.run_local(r)
        self.assertBlocks(proc, ".githooks/commit-msg has no '%s' line" % MARKER)
        self.assertIn("copy templates/githooks/commit-msg", proc.stderr)

    def test_the_package_s_own_hooks_are_not_compared(self):
        r = self.repo()  # settings say "self": true
        self._install(r, lambda h, t: "#!/bin/sh\n# commit-checks\n")
        self.assertPasses(self.run_local(r))


UNWRAPPED = "#!/usr/bin/env bash\n# What this does.\nset -euo pipefail\necho ok\n"
WRAPPED = '#!/usr/bin/env bash\n# What this does.\nmain() {\nset -euo pipefail\necho ok\n}\nmain "$@"; exit\n'
HEREDOC = ("#!/bin/sh\n\n# header\n\ncat <<'END'\n  indented\n\ttabbed\n# not a comment\n}\nmain \"$@\"\n\nEND\n"
           "cat <<-END\n\tkept\n\tEND\nexit 3\n")


class VerifyScriptTests(Base):
    CHECK = "verify-script"
    SCRIPT = "scripts/verify_commit.sh"

    def _repo(self, text, **kw):
        r = self.repo(**kw)
        r.stage(self.SCRIPT, text)
        return r

    def test_an_unwrapped_script_fails(self):
        r = self._repo(UNWRAPPED)
        self.assertBlocks(r.run("verify"), 'end the script with `main "$@"; exit`')
        self.assertBlocks(r.run("pre-commit"), "verify-script")

    def test_a_bare_call_at_the_end_fails(self):
        r = self._repo(WRAPPED.replace('main "$@"; exit', 'main "$@"'))
        self.assertBlocks(r.run("verify"), "verify-script")

    def test_other_wrong_shapes_fail(self):
        for text in (WRAPPED + "echo after\n", WRAPPED.replace("main() {", "echo before\nmain() {"),
                     WRAPPED.replace("\n}\n", "\n"), "#!/bin/sh\n# only comments\n"):
            with self.subTest(text=text):
                self.assertBlocks(self._repo(text).run("verify"), "verify-script")

    def test_the_staged_script_is_what_counts(self):
        r = self._repo(UNWRAPPED)
        r.write(self.SCRIPT, WRAPPED)
        self.assertBlocks(r.run("pre-commit"), "verify-script")

    def test_a_wrapped_script_passes(self):
        for text in (WRAPPED, WRAPPED.replace("; exit", "; exit $?"), WRAPPED + "\n# a note after\n"):
            with self.subTest(text=text):
                self.assertPasses(self._repo(text).run("verify"))

    def test_no_script_passes(self):
        r = self.repo()
        r.stage("README.md", "# X\n")
        self.assertPasses(r.run("verify"))

    def test_an_untracked_script_passes(self):
        r = self.repo()
        r.write(self.SCRIPT, UNWRAPPED)
        self.assertPasses(r.run("verify"))

    def test_an_allowed_finding_passes(self):
        allow = [{"rule": "verify-script", "path": self.SCRIPT, "reason": "generated elsewhere"}]
        self.assertPasses(self._repo(UNWRAPPED, settings_extra={"allow": allow}).run("verify"))

    def test_ci_runs_it_too(self):
        self.assertIn("verify-script", checks.MODES["ci"])


class WrapVerifyScriptTests(Base):
    CHECK = ""

    def run_in(self, shell, text):
        folder = tempfile.mkdtemp(prefix="cc-wrap-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "s.sh")
        with open(path, "w") as fh:
            fh.write(text)
        proc = subprocess.run([shell, path], cwd=folder, capture_output=True, text=True, env=env_for(), timeout=60)
        return proc.returncode, proc.stdout, proc.stderr

    def test_the_header_stays_and_the_lines_are_not_touched(self):
        self.assertEqual(wrap_verify_script(UNWRAPPED), WRAPPED)
        wrapped = wrap_verify_script(HEREDOC)
        head, body = HEREDOC[:HEREDOC.index("cat <<'END'")], HEREDOC[HEREDOC.index("cat <<'END'"):]
        self.assertEqual(wrapped, head + "main() {\n" + body + '}\nmain "$@"; exit\n')
        self.assertTrue(has_main_shape(wrapped))
        for shell in ("/bin/sh", "/bin/bash"):
            with self.subTest(shell=shell):
                self.assertEqual(self.run_in(shell, wrapped), self.run_in(shell, HEREDOC))

    def test_a_missing_final_newline_is_added(self):
        self.assertEqual(wrap_verify_script(UNWRAPPED.rstrip("\n")), WRAPPED)

    def test_a_wrapped_script_comes_back_unchanged(self):
        self.assertEqual(wrap_verify_script(WRAPPED), WRAPPED)

    def test_a_script_with_no_command_comes_back_unchanged(self):
        self.assertEqual(wrap_verify_script("#!/bin/sh\n# nothing\n"), "#!/bin/sh\n# nothing\n")

    def test_only_the_wrapped_script_survives_an_edit_in_place(self):
        # `cp` writes into the script's own file, as an editor that saves in place does during a long run. It is a
        # program of its own on purpose: a shell goes back to the file for the next line after one, not after a builtin.
        text = "#!/bin/sh\nyes ')' | head -n 400 > junk\ncp junk \"$0\"\necho end\n(exit 3)\n"
        for shell in ("/bin/sh", "/bin/bash"):
            with self.subTest(shell=shell):
                self.assertNotEqual(self.run_in(shell, text)[:2], (3, "end\n"))
                self.assertEqual(self.run_in(shell, wrap_verify_script(text))[:2], (3, "end\n"))
                bare = wrap_verify_script(text).replace('main "$@"; exit', 'main "$@"')  # the shell reads on after main
                self.assertNotEqual(self.run_in(shell, bare)[:2], (3, "end\n"))
