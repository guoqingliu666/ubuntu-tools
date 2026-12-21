"""Offline tests. No real desktop actions or changes to system packages."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import sogou as s


def page(*names):
    config = {"linux": [{"link": f"https://ime-sec.gtimg.com/dl/{name}"} for name in names]}
    return "window.IFE = " + json.dumps({"data": {"downloadConfig": json.dumps(config)}}) + ";"


class Downloads(unittest.TestCase):
    def test_choose_latest_for_each_cpu(self):
        content = page("sogoupinyin_4.9.1_amd64.deb", "sogoupinyin_6.1_arm64.deb",
                       "sogoupinyin_4.10.1_amd64.deb")
        self.assertEqual(s.parse_page(content, "amd64")[0], "4.10.1")
        self.assertEqual(s.parse_page(content, "arm64")[0], "6.1")
        with self.assertRaises(s.Error):
            s.parse_page(content, "riscv64")

    def test_no_untrusted_downloads(self):
        for url in ("http://ime-sec.gtimg.com/d", "https://ime-sec.gtimg.com.evil.test/d",
                    "https://ime-sec.gtimg.com@evil.test/d", "file:///tmp/anything"):
            with self.assertRaises(s.Error):
                s.check_url(url, s.OFFICIAL)
        with self.assertRaises(s.Error):
            s.parse_page("<html>changed</html>", "amd64")

    def test_fallback_is_version_and_arch_specific(self):
        for version, arch, strict in [("4.2.1.145", "amd64", True),
                                      ("4.2.1.145", "arm64", False), ("5.0", "amd64", False)]:
            with patch.object(s, "download", side_effect=OSError("test")) as download:
                with self.assertRaises(s.Error):
                    s.fetch(Path("unused"), arch, version, "official", strict)
                self.assertEqual(download.call_count, 1)

    def test_corrupt_mirror_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "pkg.deb"
            file.write_bytes(b"partial")
            with patch.object(s, "download", side_effect=[OSError("test"), None]) as download:
                with self.assertRaisesRegex(s.Error, "SHA-256"):
                    s.fetch(file, "amd64", "4.2.1.145", "official")
                self.assertEqual(download.call_count, 2)

    def test_real_deb_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "package"
            (root / "DEBIAN").mkdir(parents=True)
            deb = Path(folder) / "package.deb"
            for pkg in ("sogoupinyin", "unrelated"):
                (root / "DEBIAN/control").write_text(
                    f"Package: {pkg}\nVersion: 5.0\nArchitecture: amd64\n"
                    "Maintainer: Test <test@example.org>\nDescription: Empty test package\n")
                subprocess.run(["dpkg-deb", "--build", str(root), str(deb)], check=True)
                if pkg == "sogoupinyin":
                    self.assertEqual(s.verify(deb, "amd64", "5.0"), "5.0")
                else:
                    with self.assertRaises(s.Error):
                        s.verify(deb, "amd64", "5.0")
                with self.assertRaises(s.Error):
                    s.verify(deb, "amd64", "5.1")
                with self.assertRaises(s.Error):
                    s.verify(deb, "arm64")

    def test_apt_never_removes(self):
        with patch.object(s, "run") as run:
            s.apt_install(Path("test.deb"))
            simulate, install = run.call_args_list[-2:]
            self.assertIn("--simulate", simulate.args)
            self.assertIn("--no-remove", simulate.args)
            self.assertIn("--no-remove", install.args)
            self.assertEqual(install.args[:2], ("sudo", "apt-get"))

    def test_up_to_date_skips_download_and_apt(self):
        args = argparse.Namespace(command="install", deb=None, sha256=None, official_only=False)
        with patch.object(s, "installed", return_value="5.0"), \
             patch.object(s, "latest", return_value=("5.0", "unused")), \
             patch.object(s, "fetch") as fetch, patch.object(s, "apt_install") as apt:
            s.prepare(args, "amd64")
            fetch.assert_not_called()
            apt.assert_not_called()


class Configuration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.state = self.home / "state"
        self.state.mkdir()
        for key, value in (("HOME", self.home), ("STATE", self.state)):
            mock = patch.object(s, key, value)
            mock.start()
            self.addCleanup(mock.stop)

    def test_first_run_and_repeat(self):
        files = s.plan("4.2.1.145")
        self.assertIn("--disable fcitx-sogoupinyinhxm", files[s.SERVICE])
        self.assertIn("Restart=always", files[s.SERVICE])
        self.assertIn("fcitx-keyboard-us:True,sogoupinyin:True", files[s.PROFILE])
        self.assertIn("CTRL_SPACE", files[s.CONFIG])
        s.apply_files(files)
        self.assertEqual(s.plan("4.2.1.145"), {})
        self.assertNotIn("--disable", s.plan("5.0")[s.SERVICE])
        for name in (".profile", ".xinputrc"):
            subprocess.run(["sh", "-n", str(self.home / name)], check=True)

    def test_im_config_does_not_spawn_second_daemon(self):
        for phase, expected in [(1, "fcitx"), (2, "")]:
            result = subprocess.check_output(
                ["sh", "-c", f'IM_CONFIG_PHASE={phase}\nrun_im() {{ echo "$1"; }}\n' + s.LOGIN],
                text=True)
            self.assertEqual(result.strip(), expected)

    def test_keep_other_layouts_and_hotkeys(self):
        s.apply_files({s.PROFILE: "[Profile]\nEnabledIMList=fcitx-keyboard-de:True,other:True,"
                                  "sogoupinyin:False\nWidePunc=False\n",
                       s.CONFIG: "[Hotkey]\nTriggerKey=CTRL_ALT_SPACE\n"})
        plan = s.plan("4.2.1.145")
        self.assertIn("fcitx-keyboard-de:True,sogoupinyin:True,other:True", plan[s.PROFILE])
        self.assertIn("WidePunc=False", plan[s.PROFILE])
        self.assertNotIn(s.CONFIG, plan)

    def test_custom_input_script_is_preserved(self):
        s.apply_files({".xinputrc": "export CUSTOM=1\n"})
        with self.assertRaises(s.Error):
            s.plan("5.0")
        self.assertEqual(s.read(".xinputrc"), "export CUSTOM=1\n")

    def test_snapshot_restore(self):
        old = {".profile": "# profile\n", ".xinputrc": "run_im ibus\n",
               s.AUTOSTART + "fcitx5.desktop": "[Desktop Entry]\nExec=fcitx5\n"}
        s.apply_files(old)
        with patch("shutil.which", return_value=None):
            changes = s.plan("4.2.1.145")
        folder = s.snapshot(changes, {})
        s.apply_files(changes)
        self.assertIsNone(s.read(s.AUTOSTART + "fcitx5.desktop"))
        s.undo_files(folder, json.loads((folder / "state.json").read_text()))
        for name, text in old.items():
            self.assertEqual(s.read(name), text)
        self.assertIsNone(s.read(s.SERVICE))

    def test_failed_start_rolls_back_user_files(self):
        s.apply_files({".profile": "# original\n"})
        with patch.object(s, "installed", return_value="4.2.1.145"), \
             patch("shutil.which", return_value="/usr/bin/fcitx"), \
             patch.object(s, "running", return_value=False), \
             patch.object(s, "enabled", return_value=False), \
             patch.object(s, "has_fcitx", return_value=False), \
             patch.object(s, "ctl"), patch("time.sleep"), patch.object(s, "health", return_value=False):
            with self.assertRaises(s.Error):
                s.configure()
        self.assertEqual(s.read(".profile"), "# original\n")
        self.assertIsNone(s.read(s.SERVICE))
        self.assertIsNone(s.read(s.PROFILE))
        self.assertTrue(list(self.state.glob("*/restored")))


if __name__ == "__main__":
    unittest.main()
