"""install-tools: a pinned tarball is checked, unpacked and version-tested before it lands. No network here."""
import hashlib
import io
import os
import shutil
import tarfile
import tempfile
import unittest
from unittest import mock

from commit_checks import tools
from commit_checks.errors import CheckError

PLAT = "linux_x64"
GOOD = b"#!/bin/sh\necho 9.9.9\n"


def tarball(member="betterleaks", kind="file", data=GOOD):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo(member)
        if kind == "file":
            info.size = len(data)
            info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
        elif kind == "symlink":
            info.type = tarfile.SYMTYPE
            info.linkname = "/bin/sh"
            tf.addfile(info)
        else:
            info.type = tarfile.DIRTYPE
            tf.addfile(info)
    return buf.getvalue()


class ToolsTests(unittest.TestCase):
    CHECK = "tools"

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="cc-tools-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.fetches = []

    def install(self, blob, want=None, version="9.9.9", name="betterleaks"):
        """Run install with a fake fetch serving blob; the pinned hash is want, else the blob's own."""
        want = want or hashlib.sha256(blob).hexdigest()
        spec = dict(tools.TOOLS[name], version=version, platforms={PLAT: want})

        def fetch(url, dest):
            self.fetches.append(url)
            with open(dest, "wb") as fh:
                fh.write(blob)

        with mock.patch.dict(os.environ, {"COMMIT_CHECKS_TOOLS_DIR": self.dir}), \
                mock.patch.dict(tools.TOOLS, {name: spec}):
            return tools.install(name, fetch=fetch, plat=PLAT)

    def target(self, version="9.9.9", name="betterleaks"):
        return os.path.join(self.dir, name, version, name)

    def assertNothingLeft(self, version="9.9.9", name="betterleaks"):
        target = self.target(version, name)
        self.assertFalse(os.path.lexists(target))
        self.assertEqual(os.listdir(os.path.dirname(target)), [])  # no temp file either

    def test_a_good_install_places_an_executable_binary(self):
        self.assertIn("installed", self.install(tarball()))
        self.assertTrue(os.access(self.target(), os.X_OK))
        self.assertIn("v9.9.9/betterleaks_9.9.9_linux_x64.tar.gz", self.fetches[0])

    def test_a_wrong_hash_installs_nothing(self):
        with self.assertRaisesRegex(CheckError, "SHA-256"):
            self.install(tarball(), want="0" * 64)
        self.assertNothingLeft()

    def test_an_archive_without_the_member_installs_nothing(self):
        with self.assertRaisesRegex(CheckError, "no betterleaks"):
            self.install(tarball(member="other"))
        self.assertNothingLeft()

    def test_a_symlink_or_folder_member_installs_nothing(self):
        for kind in ("symlink", "dir"):
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(CheckError, "not a regular file"):
                    self.install(tarball(kind=kind))
                self.assertNothingLeft()

    def test_a_wrong_version_installs_nothing(self):
        with self.assertRaisesRegex(CheckError, "does not report version 1.2.3"):
            self.install(tarball(), version="1.2.3")
        self.assertNothingLeft("1.2.3")

    def test_an_archive_that_is_not_a_tarball_installs_nothing(self):
        with self.assertRaisesRegex(CheckError, "cannot unpack"):
            self.install(b"not a tarball")
        self.assertNothingLeft()

    def test_a_failed_download_installs_nothing(self):
        def fetch(url, dest):
            raise CheckError("download failed")

        with mock.patch.dict(os.environ, {"COMMIT_CHECKS_TOOLS_DIR": self.dir}):
            with self.assertRaisesRegex(CheckError, "download failed"):
                tools.install("betterleaks", fetch=fetch, plat=PLAT)
        self.assertFalse(os.path.lexists(os.path.join(self.dir, "betterleaks", tools.BETTERLEAKS_VERSION, "betterleaks")))

    def test_an_installed_tool_is_left_alone(self):
        self.install(tarball())
        self.fetches.clear()
        self.assertIn("already installed", self.install(tarball()))
        self.assertEqual(self.fetches, [])

    def test_a_broken_installed_tool_is_replaced(self):
        os.makedirs(os.path.dirname(self.target()))
        with open(self.target(), "w") as fh:
            fh.write("#!/bin/sh\necho 0.0.1\n")
        os.chmod(self.target(), 0o755)
        self.assertIn("installed", self.install(tarball()))
        with open(self.target(), "rb") as fh:
            self.assertEqual(fh.read(), GOOD)

    def test_the_table_holds_a_checksum_for_each_platform(self):
        for name, spec in tools.TOOLS.items():
            with self.subTest(name=name):
                self.assertEqual(set(spec["platforms"]), {"darwin_arm64", "darwin_x64", "linux_x64", "linux_arm64"})
                for plat, digest in spec["platforms"].items():
                    self.assertRegex(digest, r"^[0-9a-f]{64}$", plat)

    def test_each_platform_downloads_the_archive_the_release_names(self):
        base = "https://github.com/%s/releases/download/v%s/%s_%s_%s.tar.gz"
        repos = {"betterleaks": "betterleaks/betterleaks", "vale": "vale-cli/vale"}
        vale_names = {"darwin_arm64": "macOS_arm64", "darwin_x64": "macOS_64-bit", "linux_x64": "Linux_64-bit",
                      "linux_arm64": "Linux_arm64"}

        def fetch(url, dest):
            self.fetches.append(url)
            raise CheckError("stop here")

        for name, repo in repos.items():
            version = tools.TOOLS[name]["version"]
            for plat in vale_names:
                with self.subTest(name=name, plat=plat):
                    self.fetches.clear()
                    with mock.patch.dict(os.environ, {"COMMIT_CHECKS_TOOLS_DIR": self.dir}):
                        with self.assertRaisesRegex(CheckError, "stop here"):
                            tools.install(name, fetch=fetch, plat=plat)
                    release = vale_names[plat] if name == "vale" else plat
                    self.assertEqual(self.fetches, [base % (repo, version, name, version, release)])

    def test_vale_is_accepted_only_when_it_reports_the_pinned_version(self):
        for answer, ok in (("vale version 9.9.9", True), ("9.9.9", False), ("vale version 9.9.10", False),
                           ("vale version 9.9.9-rc1", False)):
            with self.subTest(answer=answer):
                blob = tarball(member="vale", data=("#!/bin/sh\n[ \"$1\" = --version ] && echo '%s'\n" % answer).encode())
                shutil.rmtree(os.path.join(self.dir, "vale"), True)
                if ok:
                    self.assertIn("installed vale 9.9.9", self.install(blob, name="vale"))
                else:
                    with self.assertRaisesRegex(CheckError, "does not report version 9.9.9"):
                        self.install(blob, name="vale")
                    self.assertNothingLeft(name="vale")


if __name__ == "__main__":
    unittest.main()
