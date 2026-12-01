import json

from support import Base


def lock(packages):
    base = {"": {"name": "app", "version": "1.0.0"}}
    base.update(packages)
    return json.dumps({"name": "app", "lockfileVersion": 3, "packages": base})


def pkg(version):
    return json.dumps({"name": "x", "version": version})


class NpmInstalledTests(Base):
    CHECK = "npm-installed"

    def make(self, packages, installed, folder=""):
        """Track the lockfile; leave node_modules untracked and ignored."""
        r = self.repo()
        pre = folder + "/" if folder else ""
        r.write(".gitignore", r.git("show", ":.gitignore").stdout + "node_modules/\n")
        r.git("add", ".gitignore")
        r.stage(pre + "package-lock.json", lock(packages))
        for key, version in installed.items():
            r.write(pre + key + "/package.json", version if version.startswith("{") or version == "nope" else pkg(version))
        return r

    def test_a_different_version_is_blocked(self):
        r = self.make({"node_modules/@s/p": {"version": "0.8.55"}}, {"node_modules/@s/p": "0.8.19"})
        for mode in ("verify", "pre-commit"):
            p = r.run(mode)
            self.assertBlocks(p, "FAIL npm-installed: node_modules/@s/p (package-lock.json has 0.8.55, installed 0.8.19; run npm ci)")

    def test_a_missing_package_is_blocked(self):
        r = self.make({"node_modules/a": {"version": "1.0.0"}, "node_modules/b": {"version": "2.0.0"}}, {"node_modules/a": "1.0.0"})
        self.assertBlocks(r.run("verify"), "package-lock.json has 2.0.0, not installed; run npm ci")

    def test_an_installed_package_json_that_is_not_json_is_blocked(self):
        r = self.make({"node_modules/a": {"version": "1.0.0"}}, {"node_modules/a": "nope"})
        self.assertBlocks(r.run("verify"), "installed copy is broken")

    def test_a_nested_lockfile_gets_its_folder_prefix(self):
        r = self.make({"node_modules/x": {"version": "3.0.0"}}, {"node_modules/x": "2.0.0"}, folder="platforms/web")
        r.write("platforms/web/node_modules/x/package.json", pkg("2.0.0"))
        self.assertBlocks(r.run("verify"), "platforms/web/node_modules/x (platforms/web/package-lock.json has 3.0.0, installed 2.0.0; run npm ci)")

    def test_a_lockfile_without_packages_is_an_error(self):
        r = self.repo()
        r.stage("package-lock.json", json.dumps({"lockfileVersion": 1, "dependencies": {}}))
        r.write("node_modules/a/package.json", pkg("1.0.0"))
        self.assertErrors(r.run("verify"), "npm 7 or later")

    def test_an_entry_without_a_version_is_an_error(self):
        r = self.make({"node_modules/a": {}}, {"node_modules/a": "1.0.0"})
        self.assertErrors(r.run("verify"), "has no version")

    def test_matching_versions_pass(self):
        r = self.make({"node_modules/a": {"version": "1.0.0"}}, {"node_modules/a": "1.0.0"})
        self.assertPasses(r.run("verify"))
        self.assertPasses(r.run("pre-commit"))

    def test_no_lockfile_passes_silently(self):
        r = self.repo()
        p = r.run("verify")
        self.assertPasses(p)
        self.assertNotIn("npm-installed", p.stderr)

    def test_no_node_modules_passes_with_a_notice(self):
        r = self.repo()
        r.stage("package-lock.json", lock({"node_modules/a": {"version": "1.0.0"}}))
        p = r.run("verify")
        self.assertPasses(p)
        self.assertIn("NOTICE: npm-installed: no node_modules beside package-lock.json; nothing installed to compare (CI installs with npm ci)", p.stderr)

    def test_a_missing_optional_package_passes(self):
        r = self.make({"node_modules/a": {"version": "1.0.0"}, "node_modules/o": {"version": "1.0.0", "optional": True},
                       "node_modules/d": {"version": "1.0.0", "devOptional": True}}, {"node_modules/a": "1.0.0"})
        self.assertPasses(r.run("verify"))

    def test_link_and_workspace_entries_pass(self):
        r = self.make({"packages/lib": {"version": "1.0.0"}, "node_modules/lib": {"resolved": "packages/lib", "link": True},
                       "node_modules/a": {"version": "1.0.0"}}, {"node_modules/a": "1.0.0"})
        self.assertPasses(r.run("verify"))

    def test_a_matching_nested_package_passes(self):
        r = self.make({"node_modules/a": {"version": "1.0.0"}, "node_modules/a/node_modules/b": {"version": "2.0.0"}},
                      {"node_modules/a": "1.0.0", "node_modules/a/node_modules/b": "2.0.0"})
        self.assertPasses(r.run("verify"))

    def test_an_allow_entry_covers_a_finding(self):
        r = self.make({"node_modules/a": {"version": "2.0.0"}}, {"node_modules/a": "1.0.0"})
        r.settings(allow=[{"rule": "npm-installed", "path": "node_modules/a", "reason": "pinned on purpose"}])
        self.assertPasses(r.run("verify"))
