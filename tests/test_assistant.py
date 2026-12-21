"""No package changes or authentication dialogs. The GTK checks need a display."""
import os
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError

import sogou

try:
    import assistant as ui
except (ImportError, ValueError):
    ui = None


class AptAuthorization(unittest.TestCase):
    def test_apt_is_the_only_elevated_program(self):
        with patch.object(sogou, "run", return_value=subprocess.CompletedProcess([], 0)) as calls:
            sogou.apt_install(Path("/tmp/example.deb"), graphical=True)
            args = [c.args for c in calls.call_args_list]
        self.assertEqual(args[-1][:3], ("/usr/bin/pkexec", "--disable-internal-agent", "/usr/bin/apt-get"))
        self.assertEqual(sum("pkexec" in cmd[0] for cmd in args), 1)
        self.assertIn("--simulate", args[-2])
        self.assertIn("--no-remove", args[-1])
        self.assertIn("--no-remove", args[-2])
        self.assertNotIn("sudo", str(args))

    def test_cancel_auth_stops_install(self):
        with patch.object(sogou, "run", return_value=subprocess.CompletedProcess([], 126)):
            with self.assertRaisesRegex(sogou.Error, "未授权"):
                sogou.graphical_apt("install", "fcitx")

    def test_refresh_then_recheck_before_install(self):
        ok = subprocess.CompletedProcess([], 0)
        bad = subprocess.CompletedProcess([], 100)
        with patch.object(sogou, "run", side_effect=[ok, bad, ok, ok, ok, ok]) as calls:
            sogou.apt_install(None, graphical=True)
        self.assertEqual(calls.call_args_list[2].args[-1], "update")
        self.assertIn("--simulate", calls.call_args_list[-2].args)


@unittest.skipUnless(ui is not None, "Requires PyGObject GTK 3")
class Messages(unittest.TestCase):
    def test_messages(self):
        for exc, word in ((URLError("unreachable"), "下载"),
                          (sogou.Error("SHA-256 不匹配"), "检查"),
                          (sogou.Error("系统未授权安装"), "授权"),
                          (BlockingIOError(), "任务")):
            self.assertIn(word, ui.describe_error(exc)[0])


@unittest.skipUnless(ui is not None and os.getenv("DISPLAY"), "Needs GTK and a display")
class Window(unittest.TestCase):
    def setUp(self):
        # Keep the native window unmapped. The test must not take desktop focus.
        self.window = ui.Gtk.Window()
        self.window.show_all = lambda: self.window.get_child().show_all()
        self.addCleanup(self.window.destroy)
        self.panel = ui.Panel(self.window)

    def test_actions(self):
        for state, label in [(("", False, False), "一键安装"),
                             (("4", False, True), "一键修复"),
                             (("4", True, False), "知道了"),
                             (("4", True, True), "检查并更新")]:
            self.panel.set_state(state)
            self.assertEqual(self.panel.primary.get_label(), label)
            self.assertEqual(self.panel.test.get_visible(), state[1] and state[2])

    def test_wayland_notice(self):
        self.panel.wayland = True
        self.panel.set_state(("", False, False))
        self.assertIn("Wayland", self.panel.foot.get_text())

    def test_restore_needs_confirmation(self):
        with patch.object(sogou, "last_backup", return_value=Path("/tmp/test")), \
             patch.object(self.panel, "dialog", return_value=False), \
             patch.object(self.panel, "begin") as start:
            self.panel.restore()
            start.assert_not_called()

    def test_one_click_install(self):
        self.panel.set_state(("", False, False))
        self.panel.wayland = False
        with patch.object(sogou, "main", return_value=0) as install, \
             patch.object(ui, "inspect", return_value=("4", True, False)):
            self.panel.primary.clicked()
            self.assertFalse(self.panel.local.get_sensitive())
            self.assertTrue(self.panel.close())
            deadline = time.monotonic() + 4
            while self.panel.busy and time.monotonic() < deadline:
                ui.GLib.MainContext.default().iteration(False)
                time.sleep(0.005)
            install.assert_called_once_with(["install"], graphical=True, confirmed_backup=None)
            self.assertFalse(self.panel.busy)
            self.assertIn("重新登录", self.panel.title.get_text())
