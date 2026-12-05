"""Layout and recipe checks for the packages in this repository.

Run with the rest of the suite:

    python3 -m unittest discover -s tests

The checks read the recipes as text (they never source a PKGBUILD or run
makepkg), so they run anywhere, with no network and no container.

What is expected of each package is written down in EXPECTED below. When a
package is added, or gains an Alpine recipe, update that table (and
ALPINE_EXPECTED); the tests fail on a package directory they do not know, so
the table cannot silently fall behind the tree.
"""

import json
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path


def find_root():
    for parent in Path(__file__).resolve().parents:
        if (parent / "packages").is_dir() and (parent / "tools").is_dir():
            return parent
    raise RuntimeError("repository root (with packages/ and tools/) not found")


ROOT = find_root()
PACKAGES = ROOT / "packages"
PKGREPO = ROOT / "tools" / "pkgrepo"

# name -> what its Arch recipe must declare.
#   arch:  the exact pacman architectures (README's aarch64 / armv7h columns)
#   epoch: "1" for packages that replace an Arch package of the same name
EXPECTED = {
    "libqmi": {"arch": {"aarch64", "armv7h"}, "epoch": "1"},
    "libva-v4l2-request": {"arch": {"aarch64"}, "epoch": None},
    "mesa": {"arch": {"aarch64"}, "epoch": "1"},
    "linux-orchard-apple-16k": {"arch": {"aarch64"}, "epoch": None},
    "linux-orchard-apple-4k": {"arch": {"aarch64"}, "epoch": None},
    "linux-orchard-apple-armv7": {"arch": {"armv7h"}, "epoch": None},
}

# orchard's kernel packages: version is orchard's, hooks run boot-entries.
KERNELS = {
    "linux-orchard-apple-16k",
    "linux-orchard-apple-4k",
    "linux-orchard-apple-armv7",
}
# The two 64-bit kernels conflict with each other.
KERNEL_CONFLICTS = {
    "linux-orchard-apple-16k": "linux-orchard-apple-4k",
    "linux-orchard-apple-4k": "linux-orchard-apple-16k",
}

# Packages that must have an alpine/ recipe. Empty while only Arch is
# published; the kernels are the first to gain one, add them here then.
ALPINE_EXPECTED = set()
ALPINE_ARCHES = {"aarch64", "armv7"}


def read(path):
    return path.read_text(encoding="utf-8")


def scalar(text, name):
    """Value of `name=value` (quotes and trailing comment removed), or None."""
    m = re.search(rf"^{name}=(.*)$", text, re.M)
    if not m:
        return None
    return m.group(1).split(" #")[0].strip().strip("\"'")


def array(text, name):
    """Items of `name=(a b c)` (may span lines), or None."""
    m = re.search(rf"^{name}=\((.*?)\)", text, re.M | re.S)
    if not m:
        return None
    return shlex.split(m.group(1), comments=True)


def pkgnames(text):
    names = array(text, "pkgname")
    if names is None:
        one = scalar(text, "pkgname")
        names = [one] if one else []
    return names


def package_dirs():
    return sorted(
        p.name for p in PACKAGES.iterdir()
        if p.is_dir() and not p.name.startswith(".")
    )


class TestTree(unittest.TestCase):
    def test_expected_packages_exist(self):
        for name in EXPECTED:
            with self.subTest(package=name):
                self.assertTrue((PACKAGES / name).is_dir(), f"packages/{name}/ missing")

    def test_no_unlisted_packages(self):
        # Also catches a stray directory such as packages/test/ or packages/tests/.
        unknown = set(package_dirs()) - set(EXPECTED)
        self.assertFalse(
            unknown,
            f"not in EXPECTED (add them to tests/test_pkgrepo.py): {sorted(unknown)}",
        )

    def test_source_json(self):
        for name in EXPECTED:
            with self.subTest(package=name):
                path = PACKAGES / name / "source.json"
                self.assertTrue(path.is_file(), f"{path.relative_to(ROOT)} missing")
                data = json.loads(read(path))
                self.assertIsInstance(data, dict)
                self.assertTrue(data, "source.json is empty")
                if "track" in data:
                    self.assertIsInstance(data["track"], str)
                    self.assertTrue(data["track"])


class TestArchRecipes(unittest.TestCase):
    def recipe(self, name):
        path = PACKAGES / name / "arch" / "PKGBUILD"
        self.assertTrue(path.is_file(), f"{path.relative_to(ROOT)} missing")
        return read(path)

    def test_pkgname_matches_directory(self):
        for name in EXPECTED:
            with self.subTest(package=name):
                self.assertIn(name, pkgnames(self.recipe(name)))

    def test_version_fields(self):
        for name, want in EXPECTED.items():
            with self.subTest(package=name):
                text = self.recipe(name)
                self.assertTrue(scalar(text, "pkgver"), "pkgver missing or empty")
                pkgrel = scalar(text, "pkgrel")
                self.assertIsNotNone(pkgrel, "pkgrel missing")
                self.assertRegex(pkgrel, r"^[1-9]\d*$")
                self.assertEqual(scalar(text, "epoch"), want["epoch"])

    def test_architectures(self):
        for name, want in EXPECTED.items():
            with self.subTest(package=name):
                got = array(self.recipe(name), "arch")
                self.assertIsNotNone(got, "arch=() missing")
                self.assertEqual(set(got), want["arch"])


class TestKernelPackages(unittest.TestCase):
    def test_conflict_with_each_other(self):
        for name, other in KERNEL_CONFLICTS.items():
            with self.subTest(package=name):
                text = read(PACKAGES / name / "arch" / "PKGBUILD")
                self.assertIn(other, array(text, "conflicts") or [])

    def test_version_is_orchards(self):
        # 0.4.0-1: orchard's release number, not a commit or date.
        for name in KERNELS:
            with self.subTest(package=name):
                text = read(PACKAGES / name / "arch" / "PKGBUILD")
                self.assertRegex(scalar(text, "pkgver"), r"^\d+\.\d+\.\d+$")

    def test_hooks_run_boot_entries(self):
        for name in KERNELS:
            with self.subTest(package=name):
                arch_dir = PACKAGES / name / "arch"
                files = [p for p in arch_dir.rglob("*") if p.is_file()]
                self.assertTrue(
                    any("boot-entries" in read(p) for p in files),
                    "no file in arch/ mentions boot-entries",
                )


class TestAlpineRecipes(unittest.TestCase):
    def test_expected_alpine_recipes_exist(self):
        for name in ALPINE_EXPECTED:
            with self.subTest(package=name):
                self.assertTrue((PACKAGES / name / "alpine" / "APKBUILD").is_file())

    def test_present_alpine_recipes(self):
        # Arch-only packages are fine; any alpine/ that does exist must be sound.
        for name in EXPECTED:
            apkbuild = PACKAGES / name / "alpine" / "APKBUILD"
            if not apkbuild.is_file():
                continue
            with self.subTest(package=name):
                text = read(apkbuild)
                self.assertEqual(scalar(text, "pkgname"), name)
                self.assertTrue(scalar(text, "pkgver"), "pkgver missing or empty")
                self.assertRegex(scalar(text, "pkgrel") or "", r"^\d+$")  # r0 is valid
                arches = set((scalar(text, "arch") or "").split())
                self.assertTrue(arches, "arch missing")
                self.assertLessEqual(arches, ALPINE_ARCHES)

    def test_kernel_versions_agree_across_bases(self):
        for name in KERNELS:
            apkbuild = PACKAGES / name / "alpine" / "APKBUILD"
            if not apkbuild.is_file():
                continue
            with self.subTest(package=name):
                arch = read(PACKAGES / name / "arch" / "PKGBUILD")
                self.assertEqual(
                    scalar(read(apkbuild), "pkgver"), scalar(arch, "pkgver")
                )


class TestTool(unittest.TestCase):
    def test_help_runs(self):
        if not PKGREPO.is_file():
            self.skipTest("tools/pkgrepo not present")
        result = subprocess.run(
            [sys.executable, str(PKGREPO), "--help"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.strip())


if __name__ == "__main__":
    unittest.main()
