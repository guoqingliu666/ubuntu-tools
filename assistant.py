#!/usr/bin/python3
"""GTK desktop frontend. Run as the signed-in user, never as root."""
import os
from pathlib import Path
import threading
from urllib.error import URLError

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango
import sogou

TITLE = "搜狗拼音助手"
CSS = b"""
#page { background: #f5f6f9; color: #1c2638; }
#page label { color: #1c2638; }
#page #mark { background: #c34419; border-radius: 14px; color: white;
               font-size: 27px; font-weight: bold; }
#page #heading { font-size: 21px; font-weight: bold; }
#page #tagline, #page #foot { color: #58677b; font-size: 13px; }
#page #panel { background: white; border-radius: 14px; border: 1px solid #dfe3ea; }
#page #title { font-size: 19px; font-weight: bold; }
#page #copy { color: #425069; font-size: 15px; }
#page button { font-size: 14px; padding: 9px 14px; border-radius: 9px; }
#page #action { background: #bc4017; box-shadow: none; border: none; min-height: 32px; }
#page #action:hover { background: #a63812; }
#page #action:disabled { background: #996f62; }
#page #action label { color: white; font-size: 16px; font-weight: bold; text-shadow: none; }
#page #minor { background: transparent; border: none; box-shadow: none; }
#page #minor:hover { background: #e7eaf1; }
#page #minor label { color: #405677; text-shadow: none; }
#page #minor:disabled label { color: #879199; }
#page progress { background: #bc4017; }
#page entry { min-height: 36px; padding: 3px 12px; }
"""


def label(text, name):
    widget = Gtk.Label(label=text, xalign=0)
    widget.set_name(name)
    widget.set_line_wrap(True)
    widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    widget.set_max_width_chars(42)
    return widget


def button(text, name, callback):
    widget = Gtk.Button(label=text)
    widget.set_name(name)
    widget.connect("clicked", callback)
    return widget


def describe_error(exc):
    message = str(exc)
    if isinstance(exc, BlockingIOError):
        return "已有安装任务在运行", "请等上一次操作结束后再试。"
    if isinstance(exc, (URLError, TimeoutError, ConnectionError)) or "官网下载失败" in message:
        return "暂时无法下载", "请检查网络后重试。已有搜狗安装包时，也可以点下方的「本地安装」。"
    if "fcitx-ui-qimpanel" in message or "fcitx5 或" in message:
        return "已有其他输入法与搜狗冲突", "为保留现有输入法，助手已停止安装。可请熟悉 Ubuntu 的人查看详细信息。"
    if "未授权" in message:
        return "还没有完成授权", message
    if "SHA-256" in message or "不匹配" in message or "不一致" in message:
        return "安装包未通过检查", "已停止安装。请重新下载与这台电脑匹配的搜狗安装包。"
    if "lock" in message.lower() or "锁" in message:
        return "系统正在安装其他软件", "请等待系统更新结束，关闭应用中心后重试。"
    if "apt-get" in message or "系统安装" in message:
        return "系统未能装好所需软件", "请关闭应用中心，检查网络和 Ubuntu 软件源后重试。"
    if "启动检查" in message:
        return "搜狗服务未能启动", "请保存工作，注销再登录，然后打开助手重试。"
    if "DISPLAY" in message or "图形" in message:
        return "未检测到可用的桌面", "请在 Ubuntu 本机桌面打开助手。搜狗需要 Xorg 或 XWayland。"
    return "操作未完成", message.splitlines()[0][:100] if message else "请查看详细信息后重试。"


def inspect():
    version = sogou.installed()
    healthy = bool(version and sogou.enabled() and sogou.health())
    login = all(os.getenv(k) == v for k, v in sogou.ENV.items())
    return version, healthy, login


class Panel:
    def __init__(self, window):
        self.window = window
        self.busy = False
        self.retry_path = None
        self.version = ""
        self.ready = False
        self.command = "install"
        self.last_error = ""
        self.wayland = os.getenv("XDG_SESSION_TYPE") == "wayland"
        window.set_default_size(500, -1)
        window.set_title(TITLE)
        window.connect("delete-event", self.close)
        style = Gtk.CssProvider()
        style.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=17)
        window.set_name("page")
        root.set_margin_start(24)
        root.set_margin_end(24)
        root.set_margin_top(24)
        root.set_margin_bottom(18)
        window.add(root)
        header = Gtk.Box(spacing=14)
        mark = label("拼", "mark")
        mark.set_xalign(0.5)
        mark.set_size_request(56, 56)
        header.pack_start(mark, False, False, 0)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        titles.add(label(TITLE, "heading"))
        titles.add(label("Ubuntu Tools  ·  社区安装工具", "tagline"))
        header.pack_start(titles, True, True, 0)
        root.pack_start(header, False, False, 0)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=13)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.set_name("panel")
        panel.set_margin_start(21)
        panel.set_margin_end(21)
        panel.set_margin_top(16)
        panel.set_margin_bottom(18)
        card.pack_start(panel, True, True, 0)
        root.pack_start(card, True, True, 0)
        self.title = label("正在检查电脑…", "title")
        self.copy = label("", "copy")
        panel.add(self.title)
        panel.add(self.copy)
        self.test = Gtk.Entry()
        self.test.set_no_show_all(True)
        self.test.set_placeholder_text("在这里试输入 nihao，再按空格")
        self.test.set_max_length(80)
        panel.add(self.test)
        self.bar = Gtk.ProgressBar()
        panel.add(self.bar)
        self.primary = button("一键安装", "action", self.primary_click)
        panel.add(self.primary)
        self.foot = label("系统需要授权时，请在 Ubuntu 弹窗中输入密码。", "foot")
        panel.add(self.foot)
        links = Gtk.Box(spacing=2, homogeneous=True)
        self.repair = button("修复输入法", "minor", lambda *_: self.begin("install" if self.command == "repair" else "repair"))
        self.local = button("本地安装", "minor", self.choose)
        self.undo = button("还原设置", "minor", self.restore)
        for item in (self.repair, self.local, self.undo):
            links.add(item)
        root.pack_start(links, False, False, 0)
        self.details = button("查看详细信息", "minor", self.show_error)
        root.pack_start(self.details, False, False, 0)
        window.show_all()
        self.details.hide()
        self.test.hide()
        self.bar.hide()
        self.controls(False)

    def close(self, *_):
        if self.busy:
            self.foot.set_text("请等待当前操作结束后再关闭窗口。")
        return self.busy

    def controls(self, enabled):
        self.primary.set_sensitive(enabled)
        self.local.set_sensitive(enabled)
        self.undo.set_sensitive(enabled and sogou.last_backup() is not None)
        self.repair.set_sensitive(enabled and bool(self.version))
        self.repair.set_label("检查并更新" if self.command == "repair" else "修复输入法")

    def set_state(self, info, after="inspect"):
        self.retry_path = None
        self.version, self.ready, login = info
        self.command = "install"
        self.test.set_visible(self.ready and login)
        if after == "restore":
            title, text, action = "设置已还原", "请先保存工作，然后注销并重新登录。搜狗软件包和个人词库已保留。", "关闭"
            self.command = "close"
        elif not self.version:
            title = "安装搜狗拼音"
            text = "自动下载适合这台电脑的最新版本，备份原有设置，并开启登录自动启动和故障恢复。"
            action = "一键安装"
        elif not self.ready:
            title = "搜狗拼音需要修复"
            text = "已安装 " + self.version + "。助手会检查设置并重新启动输入法，保留个人词库。"
            action = "一键修复"
            self.command = "repair"
        elif not login:
            title = "还差一次重新登录"
            text = "搜狗 " + self.version + " 已启动。请保存工作，再从桌面右上角菜单注销并重新登录。"
            action = "知道了"
            self.command = "close"
        else:
            title = {"repair": "修复完成", "install": "安装与检查完成"}.get(after, "搜狗服务运行正常")
            text = "当前版本 " + self.version + "。试着输入“你好”，如果只看到字母，请按 Ctrl + 空格切换。"
            action = "检查并更新"
        self.title.set_text(title)
        self.copy.set_text(text)
        self.primary.set_label(action)
        self.primary.set_visible(True)
        if self.wayland:
            tip = "当前为 Wayland。安装将使用兼容模式，部分应用可能无法输入中文。"
        elif self.command == "close":
            tip = "助手不会自动注销，也不会关闭其他应用。"
        elif self.ready:
            tip = "更新时会检查官网版本。已是最新版时无需重装。"
        else:
            tip = "需要授权时，请在 Ubuntu 的系统弹窗中输入密码。"
        self.foot.set_text(tip)
        self.controls(True)

    def primary_click(self, *_):
        if self.command == "close":
            self.window.close()
        else:
            self.begin(self.command, self.retry_path)

    def dialog(self, title, text, confirm=None):
        box = Gtk.MessageDialog(transient_for=self.window, modal=True,
                                message_type=Gtk.MessageType.QUESTION if confirm else Gtk.MessageType.INFO,
                                buttons=Gtk.ButtonsType.NONE, text=title)
        box.format_secondary_text(text)
        if confirm:
            box.add_button("取消", Gtk.ResponseType.CANCEL)
            box.add_button(confirm, Gtk.ResponseType.OK)
            box.set_default_response(Gtk.ResponseType.CANCEL)
        else:
            box.add_button("关闭", Gtk.ResponseType.CLOSE)
        result = box.run()
        box.destroy()
        return result == Gtk.ResponseType.OK

    def show_error(self, *_):
        self.dialog("详细信息", self.last_error[-1000:])

    def choose(self, *_):
        box = Gtk.FileChooserDialog(title="选择从搜狗官网下载的 .deb 文件",
                                    transient_for=self.window, action=Gtk.FileChooserAction.OPEN)
        box.add_buttons("取消", Gtk.ResponseType.CANCEL, "选择", Gtk.ResponseType.OK)
        packages = Gtk.FileFilter()
        packages.set_name("搜狗安装包 (.deb)")
        packages.add_pattern("*.deb")
        box.add_filter(packages)
        path = box.get_filename() if box.run() == Gtk.ResponseType.OK else None
        box.destroy()
        if path and self.dialog("确认安装这个文件？",
                                Path(path).name + " 中的安装脚本会以管理员权限运行。请确认文件来自可信来源。",
                                "安装"):
            self.begin("install", path)

    def restore(self, *_):
        folder = sogou.last_backup()
        if folder and self.dialog("还原上一次设置？",
                                  "这会覆盖备份后对相关设置的修改，保留软件包和个人词库。", "还原设置"):
            self.begin("restore", backup=folder)

    def pulse(self):
        if self.busy:
            self.bar.pulse()
        return self.busy

    def begin(self, command, path=None, backup=None):
        if self.busy:
            return
        self.busy = True
        self.retry_path = path
        self.controls(False)
        self.test.hide()
        self.details.hide()
        self.bar.show()
        self.primary.hide()
        self.title.set_text({"install": "正在检查和安装", "repair": "正在修复输入法",
                             "restore": "正在还原设置", "inspect": "正在检查电脑"}[command])
        self.copy.set_text("正在检查本机环境…")
        self.foot.set_text("如有系统授权弹窗，请按提示操作。")
        GLib.timeout_add(130, self.pulse)
        threading.Thread(target=self.worker, args=(command, path, backup), daemon=False).start()

    def worker(self, command, path, backup):
        try:
            if command != "inspect":
                args = [command]
                if self.wayland:
                    args.append("--allow-wayland")
                if path:
                    args.extend(["--deb", path])
                sogou.main(args, graphical=True, confirmed_backup=backup)
            GLib.idle_add(self.finish, command, inspect(), None)
        except Exception as exc:
            GLib.idle_add(self.finish, command, None, exc)

    def finish(self, command, info, error):
        self.bar.hide()
        self.busy = False
        if error is None:
            self.set_state(info, command)
        else:
            title, text = describe_error(error)
            self.last_error = str(error)
            self.primary.show()
            self.title.set_text(title)
            self.copy.set_text(text)
            self.foot.set_text("如需帮助，可查看下方的详细信息。")
            self.primary.set_label("重试" if command != "restore" else "重新检查")
            self.command = command if command in ("install", "repair") else "inspect"
            self.controls(True)
            self.details.show()
        return False


def activate(app):
    if app.get_active_window():
        app.get_active_window().present()
        return
    window = Gtk.ApplicationWindow(application=app)
    window.set_icon_name("input-keyboard")
    panel = Panel(window)
    sogou.progress = lambda message: GLib.idle_add(panel.copy.set_text, message)
    panel.begin("inspect")


if __name__ == "__main__":
    app = Gtk.Application(application_id="io.github.guoqingliu666.SogouAssistant")
    app.connect("activate", activate)
    raise SystemExit(app.run(None))
