#!/usr/bin/env python3
"""Ubuntu 桌面的搜狗拼音安装、诊断与恢复。只依赖 Python 标准库和系统命令。"""
import argparse
import configparser
import fcntl
import hashlib
import http.client
import json
import os
from io import StringIO
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

PAGE = "https://shurufa.sogou.com/linux"
OFFICIAL = {"shurufa.sogou.com", "pinyin.sogou.com", "ime-sec.gtimg.com", "ime.gtimg.com"}
MIRRORS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
KNOWN = {
    ("4.2.1.145", "amd64"): "3111af17a6abddd80b856aa9c1f579a137d69f3d735ead936ddb6e5f08b59f3b"
}
MIRROR = ("https://github.com/mars-base/sogoupinyin-debian/releases/download/"
          "v4.2.1.145/sogoupinyin_4.2.1.145_amd64.deb")
DEPS = ("fcitx fcitx-config-gtk fcitx-ui-classic fcitx-module-dbus fcitx-module-x11 "
        "fcitx-frontend-gtk2 fcitx-frontend-gtk3 fcitx-frontend-qt5 im-config "
        "libqt5qml5 libqt5quick5 libqt5quickwidgets5 libqt5svg5 qml-module-qtquick2 "
        "libgsettings-qt1 fonts-noto-cjk").split()
HOME = Path.home()
STATE = HOME / ".local/state/ubuntu-tools/sogou"
UNIT = "fcitx-sogou.service"
SERVICE = ".config/systemd/user/" + UNIT
DBUS = ".local/share/dbus-1/services/org.fcitx.Fcitx.service"
PROFILE = ".config/fcitx/profile"
CONFIG = ".config/fcitx/config"
AUTOSTART = ".config/autostart/"
ENV = {"GTK_IM_MODULE": "fcitx", "QT_IM_MODULE": "fcitx", "XMODIFIERS": "@im=fcitx"}
LIMIT = 400 * 1024 * 1024


class Error(Exception):
    pass


def run(*args, live=False, check=True, timeout=30):
    result = subprocess.run(args, text=True, errors="replace", capture_output=not live,
                            timeout=timeout, env=dict(os.environ, LC_ALL="C.UTF-8"))
    if check and result.returncode:
        raise Error(f"{args[0]} 返回 {result.returncode}。{result.stderr or result.stdout or ''}")
    return result


def ctl(*args, **kwargs):
    return run("systemctl", "--user", *args, **kwargs)


def installed(name="sogoupinyin"):
    result = run("dpkg-query", "-W", "-f=${Status} ${Version}", name, check=False)
    return result.stdout.split()[-1] if " ok installed " in result.stdout else ""


def newer(a, b):
    return run("dpkg", "--compare-versions", a, "gt", b, check=False).returncode == 0


def check_url(url, hosts):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in hosts or parsed.username is not None
            or parsed.port not in (None, 443) or "\\" in url or any(c.isspace() for c in url)):
        raise Error("下载地址或重定向不在允许的 HTTPS 来源中。")


class Redirect(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request(url, hosts):
    check_url(url, hosts)
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux) ubuntu-tools/1",
                                "Referer": PAGE})
    return build_opener(Redirect(hosts)).open(req, timeout=45)


def parse_page(page, arch):
    match = re.search(r'window\.IFE\s*=\s*', page)
    if not match:
        raise Error("官网页面结构已变化。请用 --deb 指定从搜狗取得的安装包。")
    try:
        doc = json.JSONDecoder().raw_decode(page[match.end():])[0]
        cfg = doc["data"]["downloadConfig"]
        rows = (json.loads(cfg) if isinstance(cfg, str) else cfg)["linux"]
        choices = []
        for row in rows:
            url = row["link"]
            name = urlsplit(url).path.split("/")[-1]
            m = re.fullmatch(r"sogoupinyin_([0-9]+(?:\.[0-9]+)+(?:-[0-9]+)?)_"
                             + re.escape(arch) + r"\.deb", name)
            if m:
                check_url(url, OFFICIAL)
                choices.append((m[1], url))
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise Error("无法识别搜狗官方下载配置。可使用 --deb。") from exc
    if not choices:
        raise Error(f"官网未列出可识别的 {arch} 软件包。")
    best = choices[0]
    for candidate in choices[1:]:
        if newer(candidate[0], best[0]):
            best = candidate
    return best


def latest(arch):
    with request(PAGE, OFFICIAL) as response:
        return parse_page(response.read(2_000_000).decode("utf-8", "replace"), arch)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(path, arch, version=None, expected=None):
    actual = digest(path)
    pin = KNOWN.get((version, arch))
    if (expected and expected.lower() != actual) or (pin and pin != actual):
        raise Error("SHA-256 不匹配，已拒绝该文件。")
    def field(key):
        return run("dpkg-deb", "-f", str(path.resolve()), key).stdout.strip()
    name, cpu, found = field("Package"), field("Architecture"), field("Version")
    if name != "sogoupinyin" or cpu != arch or (version and found != version):
        raise Error(f"安装包元数据不匹配，检测到 {name} {cpu} {found}。")
    if not re.fullmatch(r"[0-9][0-9a-zA-Z.+~-]*", found):
        raise Error("无法识别软件包版本。")
    if KNOWN.get((found, arch), actual) != actual:
        raise Error("安装包与已核对的同版本文件不一致。")
    print(f"已核对 {name} {found} {cpu}，SHA-256 {actual}")
    if not expected and (found, arch) not in KNOWN:
        print("该版本没有预置摘要，以上为本地计算结果。")
    return found


def progress(message):
    """Optional status target used by the graphical installer."""
    pass


def download(url, dest, hosts):
    with request(url, hosts) as response, dest.open("wb") as output:
        total = 0
        for block in iter(lambda: response.read(1024 * 1024), b""):
            total += len(block)
            if total > LIMIT:
                raise Error("安装包超过 400 MiB，已中止。")
            output.write(block)
            size = response.headers.get("Content-Length", "")
            suffix = f" / {int(size) / 1048576:.0f} MB" if size.isdecimal() else ""
            progress(f"已下载 {total / 1048576:.0f}{suffix or ' MB'}")
        length = response.headers.get("Content-Length")
        if length and total != int(length):
            raise Error("下载不完整。")


def fetch(dest, arch, version, url, official_only=False, expected=None):
    progress("正在从搜狗官网下载输入法…")
    print("从搜狗官网下载", url, flush=True)
    try:
        download(url, dest, OFFICIAL)
    except (OSError, http.client.HTTPException) as exc:
        if official_only or (version, arch) != ("4.2.1.145", "amd64"):
            raise Error(f"官网下载失败 {exc}。可用 --deb 指定本地包。") from exc
        print(f"官网连接失败 {exc}，尝试已固定摘要的备用副本", MIRROR, flush=True)
        progress("官网下载暂时不可用，正在尝试校验过的备用副本…")
        download(MIRROR, dest, MIRRORS)
    progress("正在核对安装包和文件完整性…")
    return verify(dest, arch, version, expected)


def apt_options(deb):
    options = ["--no-remove", "install", *DEPS]
    if run("apt-cache", "show", "fcitx-frontend-qt6", check=False).returncode == 0:
        options.append("fcitx-frontend-qt6")
    if deb:
        options.append(str(deb.resolve()))
    return options


def graphical_apt(*options):
    # Only apt-get receives elevated privileges. Never collect credentials in Python.
    result = run("/usr/bin/pkexec", "--disable-internal-agent", "/usr/bin/apt-get",
                 *options, timeout=None, check=False)
    if result.returncode in (126, 127):
        raise Error("系统未授权安装。请重试，并在 Ubuntu 弹窗中确认管理员密码。")
    if result.returncode:
        raise Error("系统安装未完成。请关闭应用中心，检查网络后重试。\n"
                    + (result.stderr or result.stdout)[-1400:])


def apt_install(deb, graphical=False):
    if graphical:
        progress("正在检查系统需要安装的软件…")
        options = apt_options(deb)
        # Avoid a second password prompt when the system package index is usable.
        if run("apt-get", *options, "--simulate", check=False, timeout=120).returncode:
            progress("需要更新软件列表，请在系统弹窗中授权…")
            graphical_apt("update")
            options = apt_options(deb)
            run("apt-get", *options, "--simulate", timeout=120)
        progress("请在系统弹窗中授权，然后等待安装完成…")
        graphical_apt(*options, "-y")
        return
    run("sudo", "apt-get", "update", live=True, timeout=None)
    options = apt_options(deb)
    run("apt-get", *options, "--simulate", live=True, timeout=None)
    run("sudo", "apt-get", *options, "-y", live=True, timeout=None)


def prepare(args, arch):
    current = installed()
    with tempfile.TemporaryDirectory(prefix="sogou-", dir="/tmp") as temp:
        path = Path(temp) / "sogoupinyin.deb"
        if args.deb:
            if not args.deb.is_file():
                raise Error("找不到指定的 deb 文件。")
            shutil.copyfile(args.deb, path)
            version = verify(path, arch, expected=args.sha256)
        else:
            progress("正在向搜狗官网查询最新版本…")
            version, url = latest(arch)
            print(f"官网版本 {version}，架构 {arch}，本机版本 {current or '未安装'}")
            if args.command == "check":
                print(url)
                return
            if args.command == "download" or not current or newer(version, current) or args.sha256:
                fetch(path, arch, version, url, args.official_only, args.sha256)
        if args.command == "download":
            target = Path.cwd() / f"sogoupinyin_{version}_{arch}.deb"
            if target.exists():
                verify(target, arch, version, digest(path))
            else:
                with target.open("xb") as out, path.open("rb") as src:
                    shutil.copyfileobj(src, out)
            print("安装包已保存到", target)
            return
        if current and newer(current, version):
            if args.deb:
                raise Error("本地安装包比当前版本旧，已取消降级。")
            print("保留当前较新的搜狗版本。")
        upgrade = not current or newer(version, current)
        if upgrade or any(not installed(dep) for dep in DEPS):
            apt_install(path if upgrade else None, graphical=getattr(args, "graphical", False))
        if not installed() or newer(version, installed()):
            raise Error("APT 未安装预期版本，请检查上方输出。")


UNIT_TEXT = """[Unit]
Description=Fcitx 4 with Sogou Pinyin for the graphical session
PartOf=graphical-session.target
After=dbus.socket
ConditionEnvironment=DISPLAY
StartLimitIntervalSec=60s
StartLimitBurst=5

[Service]
Type=dbus
BusName=org.fcitx.Fcitx
{comment}ExecStart=/usr/bin/fcitx -D -s 0{extra}
Restart=always
RestartSec=3s
TimeoutStartSec=15s
TimeoutStopSec=8s
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=graphical-session.target
"""
DBUS_TEXT = """[D-BUS Service]
Name=org.fcitx.Fcitx
Exec=/usr/bin/fcitx
SystemdService=fcitx-sogou.service
"""
LOGIN = """# Managed by ubuntu-tools/sogou.py. systemd starts the daemon.
if [ "$IM_CONFIG_PHASE" = 1 ]; then
    run_im fcitx
fi
"""
ENV_BLOCK = """# BEGIN ubuntu-tools sogou
export GTK_IM_MODULE=fcitx
export QT_IM_MODULE=fcitx
export XMODIFIERS=@im=fcitx
# END ubuntu-tools sogou
"""


def read(rel):
    path = HOME / rel
    if path.is_symlink():
        raise Error(f"检测到符号链接，请先检查 {path}")
    return path.read_text() if path.exists() else None


def profile_text(original):
    cfg = configparser.ConfigParser(interpolation=None, strict=False)
    cfg.optionxform = str
    cfg.read_string(original or "[Profile]\n")
    if not cfg.has_section("Profile"):
        cfg.add_section("Profile")
    table = cfg["Profile"]
    entries = {}
    for item in table.get("EnabledIMList", "").split(","):
        if ":" in item:
            key, value = item.rsplit(":", 1)
            entries[key] = value
    keyboard = next((k for k, v in entries.items()
                     if k.startswith("fcitx-keyboard-") and v == "True"), "fcitx-keyboard-us")
    entries.pop(keyboard, None)
    entries.pop("sogoupinyin", None)
    enabled = {keyboard: "True", "sogoupinyin": "True", **entries}
    im_list = ",".join(f"{key}:{value}" for key, value in enabled.items())
    if table.get("IMName") == "sogoupinyin" and table.get("EnabledIMList") == im_list:
        return original
    table["IMName"] = "sogoupinyin"
    table["EnabledIMList"] = im_list
    result = StringIO()
    cfg.write(result, space_around_delimiters=False)
    return result.getvalue()


def plan(version):
    extra = " --disable fcitx-sogoupinyinhxm" if version == "4.2.1.145" else ""
    comment = ("# The hxm tray plugin reports an ABI mismatch. Keep the hdm tray and pinyin engine.\n"
               if extra else "")
    files = {SERVICE: UNIT_TEXT.format(extra=extra, comment=comment), DBUS: DBUS_TEXT,
             PROFILE: profile_text(read(PROFILE))}
    if not read(CONFIG):
        files[CONFIG] = ("[Hotkey]\nTriggerKey=CTRL_SPACE\n\n[Program]\n"
                         "ShareStateAmongWindow=All\nDefaultInputMethodState=Active\n")
    shell = read(".profile") or ""
    if "# BEGIN ubuntu-tools sogou" not in shell:
        if not all(f"export {k}={v}" in shell.splitlines() for k, v in ENV.items()):
            files[".profile"] = shell.rstrip("\n") + "\n" + ENV_BLOCK
    xinput = read(".xinputrc") or ""
    # Keep a working im-config installation when .profile already skips its launcher.
    commands = [line.strip() for line in xinput.splitlines()
                if line.strip() and not line.lstrip().startswith("#")]
    if xinput != LOGIN and not (commands == ["run_im fcitx"] and ".profile" not in files):
        if xinput and not all(not line.strip() or line.lstrip().startswith("#")
                              or re.fullmatch(r"run_im [\w-]+", line.strip())
                              for line in xinput.splitlines()):
            raise Error("已有自定义 ~/.xinputrc，未覆盖。请先检查其中的启动命令。")
        files[".xinputrc"] = LOGIN
    for name in ("sogoupinyin-service", "sogoupinyin-watchdog"):
        files[AUTOSTART + name + ".desktop"] = (
            f"[Desktop Entry]\nType=Application\nName={name}\nHidden=true\n")
    stale = AUTOSTART + "fcitx5.desktop"
    if not shutil.which("fcitx5") and re.search(r"(?m)^Exec=(/usr/bin/)?fcitx5( |$)", read(stale) or ""):
        files[stale] = None
    return {rel: text for rel, text in files.items() if read(rel) != text}


def write_file(path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    if data is None:
        path.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.chmod(tmp.name, mode)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def snapshot(files, state):
    folder = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=STATE))
    for rel in files:
        src = HOME / rel
        if src.is_symlink():
            raise Error(f"不覆盖符号链接 {src}")
        if src.exists():
            dest = folder / "before" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    state["files"] = list(files)
    (folder / "state.json").write_text(json.dumps(state, indent=2))
    print("用户配置备份", folder)
    return folder


def apply_files(files):
    for rel, text in files.items():
        path = HOME / rel
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
        write_file(path, text.encode() if text is not None else None, mode)


def undo_files(folder, state):
    for rel in state["files"]:
        src = folder / "before" / rel
        if src.exists():
            write_file(HOME / rel, src.read_bytes(), src.stat().st_mode & 0o777)
        else:
            write_file(HOME / rel, None)


def running():
    return ctl("is-active", "--quiet", UNIT, check=False).returncode == 0


def enabled():
    return ctl("is-enabled", "--quiet", UNIT, check=False).returncode == 0


def has_fcitx():
    return run("pgrep", "-u", str(os.getuid()), "-x", "fcitx", check=False).returncode == 0


def reload_units():
    ctl("daemon-reload")
    # dbus-daemon supports reload. Other implementations monitor service directories.
    ctl("reload", "dbus.service", check=False)


def restore(folder):
    state = json.loads((folder / "state.json").read_text())
    ctl("disable", "--now", UNIT, check=False)
    undo_files(folder, state)
    reload_units()
    if state["enabled"]:
        ctl("enable", UNIT)
    if state["active"]:
        ctl("start", UNIT)
    elif state["unmanaged"] and not has_fcitx():
        run("fcitx", "-d", "-s", "0", live=True)
    (folder / "restored").touch()
    print("已还原用户配置。软件包和个人词库保持原状，请注销并重新登录。")


def health():
    if not running():
        return False
    pid = ctl("show", UNIT, "-p", "MainPID", "--value").stdout.strip()
    names = run("busctl", "--user", "--no-pager", "--no-legend", "list").stdout.splitlines()
    owners = {s.split()[0]: s.split()[1] for s in names if len(s.split()) > 1}
    display = os.environ.get("DISPLAY", "").split(":")[-1].split(".")[0]
    service = f"com.sogoupinyinsogouimebs_service.hotel_{os.getuid()}_{display}"
    plugin = Path(f"/proc/{pid}/maps")
    try:
        return (pid != "0" and owners.get("org.fcitx.Fcitx") == pid
                and owners.get(service, "-").isdigit()
                and "fcitx-sogoupinyin.so" in plugin.read_text())
    except OSError:
        return False


def wait_for_service():
    progress("正在检查搜狗拼音和自动恢复服务…")
    for _ in range(24):
        time.sleep(0.5)
        if health():
            time.sleep(1)
            if health():
                print("已确认 Fcitx、搜狗插件和搜狗后台服务均已运行。")
                return
    raise Error("启动检查未通过。请查看 journalctl --user -u fcitx-sogou -n 60")


def configure(force=False):
    version = installed()
    if not version or not shutil.which("fcitx"):
        raise Error("请先运行 install 安装搜狗和 Fcitx 4。")
    files = plan(version)
    active = running()
    state = {"active": active, "enabled": enabled(), "unmanaged": not active and has_fcitx()}
    if not files and state["enabled"] and not force and health():
        print("配置已生效，未重启正在工作的输入法。")
        return
    if not files and active and state["enabled"]:
        ctl("restart", UNIT)
        wait_for_service()
        return
    progress("正在备份原来的输入法设置…")
    folder = snapshot(files, state)
    try:
        if active:
            ctl("stop", UNIT)
        elif state["unmanaged"]:
            run("fcitx-remote", "-e", timeout=5)
            for _ in range(30):
                if not has_fcitx():
                    break
                time.sleep(0.1)
            if has_fcitx():
                raise Error("旧 Fcitx 未退出，无法接管。")
        progress("正在设置中文输入和登录自动启动…")
        apply_files(files)
        reload_units()
        ctl("enable", UNIT)
        ctl("reset-failed", UNIT, check=False)
        ctl("start", UNIT)
        wait_for_service()
    except (Exception, KeyboardInterrupt):
        print("安装配置未完成，正在还原原有用户配置。", file=sys.stderr)
        restore(folder)
        raise
    print("首次安装请保存工作，注销并重新登录。用 Ctrl + 空格切换，输入 nihao 后按空格验证。")


def desktop(allow_wayland):
    if os.geteuid() == 0:
        raise Error("请用桌面普通用户运行，无需在脚本前加 sudo。")
    if not Path("/etc/os-release").exists() or not re.search(
            r'(?m)^ID="?ubuntu"?$', Path("/etc/os-release").read_text()):
        raise Error("目前仅面向 Ubuntu。")
    if not os.getenv("DISPLAY") or os.getenv("SSH_CONNECTION"):
        raise Error("请在本机图形桌面的终端内运行。")
    session = os.getenv("XDG_SESSION_TYPE")
    if session == "wayland" and not allow_wayland:
        raise Error("当前为 Wayland。建议选择 Xorg 会话，或加 --allow-wayland 尝试 XWayland 兼容模式。")
    if session not in ("x11", "wayland"):
        raise Error("无法确认当前桌面会话类型。")
    if session == "wayland":
        print("兼容模式无法保证原生 Wayland 应用可输入中文。")
    if ctl("is-active", "--quiet", "graphical-session.target", check=False).returncode:
        raise Error("图形会话未接入用户 systemd，无法启用本服务。")
    if "DISPLAY=" + os.environ["DISPLAY"] not in ctl("show-environment").stdout.splitlines():
        raise Error("用户服务的 DISPLAY 与终端不一致，请在本机桌面重新登录。")


def last_backup():
    files = [f for f in STATE.glob("*/state.json") if not (f.parent / "restored").exists()]
    return max(files, key=lambda f: f.stat().st_mtime_ns).parent if files else None


def main(argv=None, *, graphical=False, confirmed_backup=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", nargs="?", default="install",
                     choices=["install", "check", "download", "repair", "status", "restore"],
                     help="安装或更新（默认）、查版本、下载、修复、查看状态、还原配置")
    cli.add_argument("--deb", type=Path, help="指定可信的本地搜狗 deb，跳过在线查询")
    cli.add_argument("--sha256", help="要求安装包匹配此 SHA-256")
    cli.add_argument("--official-only", action="store_true", help="禁用备用下载")
    cli.add_argument("--allow-wayland", action="store_true", help="尝试 XWayland 兼容模式")
    cli.add_argument("--dry-run", action="store_true", help="只做预检，不安装或修改配置")
    args = cli.parse_args(argv)
    args.graphical = graphical
    if args.deb and args.official_only:
        cli.error("--deb 与 --official-only 不能同时使用")
    if args.deb and args.command != "install":
        cli.error("--deb 只适用于 install")
    if args.sha256 and not re.fullmatch("[a-fA-F0-9]{64}", args.sha256):
        cli.error("--sha256 需要 64 位十六进制值")
    arch = run("dpkg", "--print-architecture").stdout.strip()
    if args.command == "status":
        print(f"架构 {arch}，会话 {os.getenv('XDG_SESSION_TYPE')}，搜狗 {installed() or '未安装'}")
        ready = enabled() and health()
        print("服务随图形登录启动", enabled(), "，运行检查", ready)
        for name, value in ENV.items():
            print(name, os.getenv(name), "✓" if os.getenv(name) == value else "请核对登录环境")
        return 0 if ready and all(os.getenv(k) == v for k, v in ENV.items()) else 1
    if args.command in ("download", "check"):
        if args.dry_run:
            args.command = "check"
        prepare(args, arch)
        return 0
    desktop(args.allow_wayland or args.command == "restore")
    if args.command != "restore" and (installed("fcitx5") or installed("fcitx-ui-qimpanel")):
        raise Error("当前存在与搜狗冲突的 fcitx5 或 fcitx-ui-qimpanel，请先检查软件包冲突。")
    if args.dry_run:
        if args.command == "install":
            if args.deb:
                verify(args.deb, arch, expected=args.sha256)
            else:
                print("官网版本及下载地址", *latest(arch))
            print("依赖预检，未安装项", [d for d in DEPS if not installed(d)])
        if args.command != "restore":
            print("可能调整的配置", list(plan(installed() or "")))
        print("预检结束，未写入配置，未执行 APT。")
        return 0
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (STATE / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.command == "restore":
            folder = last_backup()
            if not folder:
                raise Error("没有尚未还原的备份。")
            print("准备还原", folder)
            if graphical:
                if confirmed_backup != folder:
                    raise Error("备份已改变，请重新确认还原。")
            elif input("将覆盖本次调整后对相关配置的修改，输入 RESTORE 继续：") != "RESTORE":
                raise Error("已取消还原。")
            restore(folder)
        else:
            plan(installed() or "")
            before = installed()
            if args.command == "install":
                prepare(args, arch)
            configure(force=args.command == "repair" or before != installed())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Error, OSError, ValueError, configparser.Error, http.client.HTTPException,
            subprocess.SubprocessError, EOFError) as exc:
        print(f"未完成：{exc}", file=sys.stderr)
        sys.exit(1)
