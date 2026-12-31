from support import Base

LIMITS = {"changelog_max_bullets": 3, "changelog_max_characters": 40}
RELEASED = "## [0.2.3] - 2026-01-01\n\n- one\n- two\n- three\n- four, which is also far longer than forty characters are\n"
FULL = "x" * 40


def log(body, heading="## [0.2.4] - Unreleased"):
    return "# Changelog\n\nAll changes.\n\n%s\n\n%s\n%s" % (heading, body, RELEASED)


class ChangelogLengthTests(Base):
    CHECK = "changelog-length"

    def staged(self, text, settings=LIMITS):
        r = self.repo(settings_extra=dict(settings))
        r.stage("CHANGELOG.md", text)
        return r

    def assertOnly(self, r, *findings):
        """Exactly these findings, each as (line, part of the message)."""
        proc = r.run("pre-commit")
        self.assertBlocks(proc)
        for line, text in findings:
            self.assertIn("FAIL changelog-length: CHANGELOG.md:%d (%s" % (line, text), proc.stderr)
        self.assertIn("\n%d finding(s)" % len(findings), "\n" + proc.stderr)

    def test_the_fourth_bullet_and_a_long_one_fail(self):
        r = self.staged(log("- a\n- b\n- c\n- d\n- e\n"))
        self.assertOnly(r, (10, "the unreleased section has 5 bullets, over the limit of 3: leave out"))
        r.stage("CHANGELOG.md", log("- a\n- %sx\n" % FULL))
        self.assertOnly(r, (8, "the bullet has 41 characters, over the limit of 40: say what changes"))
        for mode in ("verify", "ci"):
            self.assertBlocks(r.run(mode), "FAIL changelog-length")

    def test_a_section_at_both_limits_passes(self):
        r = self.staged(log("- %s\n- %s\n- %s\n" % (FULL, FULL, FULL)))
        self.assertPasses(r.run("pre-commit"))
        self.assertPasses(r.run("verify"))

    def test_nothing_is_read_without_a_limit_and_each_limit_works_alone(self):
        text = log("- a\n- b\n- c\n- %sx\n" % FULL)
        self.assertPasses(self.staged(text, {}).run("pre-commit"))
        self.assertOnly(self.staged(text, {"changelog_max_bullets": 3}), (10, "the unreleased section has 4"))
        self.assertOnly(self.staged(text, {"changelog_max_characters": 40}), (10, "the bullet has 41"))

    def test_every_form_of_an_unreleased_heading_is_read(self):
        r = self.repo(settings_extra=dict(LIMITS))
        for heading in ("## [0.2.4] - Unreleased", "## [Unreleased]", "## [0.2.4]", "## [v0.2.4] -Unreleased", "## [0.2.4-beta.1] - Unreleased"):
            with self.subTest(heading=heading):
                r.stage("CHANGELOG.md", log("- %sx\n" % FULL, heading))
                self.assertOnly(r, (7, "the bullet has 41"))

    def test_released_sections_are_never_read(self):
        r = self.staged("# Changelog\n\n" + RELEASED)
        self.assertPasses(r.run("pre-commit"))
        # An old version without a date is not the one being written.
        r.stage("CHANGELOG.md", "# Changelog\n\n" + RELEASED + "\n## [0.2.2]\n\n- %sx\n" % FULL)
        self.assertPasses(r.run("pre-commit"))
        r.stage("CHANGELOG.md", log("", "## [Unreleased]"))
        self.assertPasses(r.run("pre-commit"))

    def test_both_open_headings_are_read(self):
        both = log("- %sx\n\n## [0.2.4] - Unreleased\n\n- %sxx\n" % (FULL, FULL), "## [Unreleased]")
        self.assertOnly(self.staged(both), (7, "the bullet has 41"), (11, "the bullet has 42"))

    def test_a_top_heading_that_cannot_be_read_fails(self):
        r = self.repo(settings_extra=dict(LIMITS))
        for heading in ("## [0.2.4] - soon", "## 0.2.4 - Unreleased", "## Unreleased", "## [unreleased]"):
            with self.subTest(heading=heading):
                r.stage("CHANGELOG.md", log("- a\n", heading))
                self.assertOnly(r, (5, "cannot tell whether this section is released"))

    def test_bullets_under_every_subheading_count_together(self):
        r = self.staged(log("### Added\n\n- a\n- b\n\n### Fixed\n\n* c\n+ d\n"))
        self.assertOnly(r, (15, "the unreleased section has 4 bullets"))

    def test_a_wrapped_bullet_is_measured_whole(self):
        half = "x" * 20
        cases = {"wrapped": "- %s\n  %s\n" % (half, half), "not indented": "- %s\n%s\n" % (half, half),
                 "a paragraph of its own": "- %s\n\n  %s\n" % (half, half), "crlf": "- %s\r\n  %s\r\n" % (half, half)}
        r = self.repo(settings_extra=dict(LIMITS))
        for name, body in cases.items():
            with self.subTest(name=name):
                r.stage("CHANGELOG.md", log(body))
                self.assertOnly(r, (7, "the bullet has 41"))  # the line break counts as one space
        r.stage("CHANGELOG.md", log("- %s\n\n%s, a paragraph after the list\n" % (half, half)))
        self.assertPasses(r.run("pre-commit"))

    def test_a_nested_bullet_is_measured_alone_and_not_counted(self):
        r = self.staged(log("- %s\n  - %s\n- b\n  - %s\n- c\n" % (FULL, FULL, FULL)))
        self.assertPasses(r.run("pre-commit"))
        r.stage("CHANGELOG.md", log("- a\n  - %sx\n" % FULL))
        self.assertOnly(r, (8, "the bullet has 41"))

    def test_the_address_of_a_link_does_not_count(self):
        body = "- %s [a](docs/%s.md#part)\n" % ("x" * 36, "y" * 60)
        r = self.staged(log(body), dict(LIMITS, links_exclude=["*"]))
        self.assertPasses(r.run("pre-commit"))
        r.stage("CHANGELOG.md", log(body.replace("[a]", "[ab]")))
        self.assertOnly(r, (7, "the bullet has 41"))

    def test_code_blocks_are_not_read(self):
        r = self.staged(log("- a\n\n  ```\n  - %sx\n  ```\n\n```\n- b\n- c\n- d\n```\n" % FULL))
        self.assertPasses(r.run("pre-commit"))

    def test_the_staged_file_the_release_block_names_is_read(self):
        release = {"source": {"type": "package-json", "path": "package.json"}, "changelog": "docs/news.md"}
        r = self.repo(settings_extra=dict(LIMITS, release=release))
        r.stage("package.json", '{"version": "0.2.4"}\n')
        r.stage("docs/news.md", log("- %sx\n" % FULL))
        r.write("docs/news.md", log("- a\n"))
        self.assertBlocks(r.run("pre-commit"), "FAIL changelog-length: docs/news.md:7 (the bullet has 41")

    def test_a_missing_file_fails(self):
        self.assertBlocks(self.repo(settings_extra=dict(LIMITS)).run("pre-commit"), "FAIL changelog-length: CHANGELOG.md")

    def test_an_allow_entry_silences_it(self):
        allow = [{"rule": "changelog-length", "path": "CHANGELOG.md", "reason": "keeps its own form"}]
        self.assertPasses(self.staged(log("- %sx\n" % FULL), dict(LIMITS, allow=allow)).run("pre-commit"))

    def test_a_bad_limit_is_an_error(self):
        for key in LIMITS:
            for value in (0, -1, "3", True, None, 2.5):
                with self.subTest(key=key, value=value):
                    self.assertErrors(self.staged(log("- a\n"), dict(LIMITS, **{key: value})).run("pre-commit"), key)
