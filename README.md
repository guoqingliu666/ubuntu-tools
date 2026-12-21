# ubuntu-tools

## Ubuntu 搜狗拼音安装与修复

`sogou.py` 是一个独立的 Python 3 程序。它从[搜狗 Linux 官网](https://shurufa.sogou.com/linux)读取当前架构的最新版本，安装搜狗及 Fcitx 4 依赖，并让用户级 systemd 在图形登录时启动输入法。以后在同一台电脑上再次运行可检查更新，版本和配置都正常时会保留正在运行的输入法。

### 在新电脑上安装

推荐使用 **Ubuntu 24.04 LTS、x86-64、GNOME 的 Xorg 会话**。请在图形桌面打开终端，以普通用户身份运行。脚本只在需要安装系统软件时调用 sudo。

```bash
mkdir -p "$HOME/ubuntu-tools" && cd "$HOME/ubuntu-tools" &&
wget -O sogou.py.new https://raw.githubusercontent.com/guoqingliu666/ubuntu-tools/main/sogou.py &&
mv sogou.py.new sogou.py && python3 sogou.py install
```

也可以从 GitHub [下载项目 ZIP](https://github.com/guoqingliu666/ubuntu-tools/archive/refs/heads/main.zip)，解压后在项目目录运行 `python3 sogou.py install`。只需要 Python 标准库，无需 pip。

首次安装后保存工作，**注销并重新登录一次**，使新启动的应用继承输入法设置。打开文本编辑器，按需用 `Ctrl + 空格` 切换，输入 `nihao` 再按空格。已有 Fcitx 配置会保留原快捷键。用 `python3 sogou.py status` 检查运行状态。

### 先确认桌面环境

```bash
echo "$XDG_SESSION_TYPE"
dpkg --print-architecture
```

| 环境 | 建议 |
| --- | --- |
| `x11` | 直接运行安装命令。需要 systemd 用户服务和 graphical-session.target。 |
| `wayland` | 如果登录界面有齿轮菜单中的 Ubuntu on Xorg，优先切换后安装。也可以运行 `python3 sogou.py install --allow-wayland` 尝试 XWayland，要求已设置 DISPLAY。原生 Wayland 应用可能无法输入中文。 |
| Ubuntu 25.10 及后续 GNOME 桌面 | [Ubuntu 已移除 GNOME 的 Xorg 会话](https://documentation.ubuntu.com/release-notes/25.10/)。脚本不会更改显示管理器。若依赖完整 X11 工作流，请选用提供 X11 会话的桌面。 |
| ARM 等其他架构 | 仅当官网提供匹配 dpkg 架构的 deb，且 APT 能解析全部依赖时可尝试。未在这些设备上进行实机验证。 |
| 已安装 Fcitx5 主程序或 fcitx-ui-qimpanel | 软件包存在冲突时安装会停止。可先用 `apt-get -s install fcitx` 查看影响。脚本不自动移除其他输入法或桌面组件。 |

### 常用命令

| 需求 | 命令 |
| --- | --- |
| 查看官网版本、本机版本和下载链接 | `python3 sogou.py check` |
| 预览依赖与配置变化，不执行安装 | `python3 sogou.py install --dry-run` |
| 安装或更新到官网最新可用版本 | `python3 sogou.py install` |
| 只允许官网下载 | `python3 sogou.py install --official-only` |
| 只下载并校验，保存到当前目录 | `python3 sogou.py download` |
| 使用可信本地包，跳过官网查询 | `python3 sogou.py install --deb /path/to/sogoupinyin.deb` |
| 查看运行状态及环境变量 | `python3 sogou.py status` |
| 已安装的输入法失效，修复配置并重启服务 | `python3 sogou.py repair` |
| 还原上一次修改的用户配置 | `python3 sogou.py restore` |

在另一台同架构的电脑下载 deb 后，可将它与 `sogou.py` 一起复制到目标电脑。若缺少 Ubuntu 软件依赖，APT 仍需要可用的软件源。每次运行 install 都会检查版本，程序不会在后台定时更新。

### 下载与校验

- 在线安装读取官网页面内的 Linux 下载配置，根据 `dpkg --print-architecture` 选择包。地址或页面格式无法识别时会停止。安装前核对包名、架构和版本，不降级已安装的搜狗。
- 官网下载链接连接失败时，仅对 `4.2.1.145 amd64` 尝试 [GitHub 备用副本](https://github.com/mars-base/sogoupinyin-debian/releases/tag/v4.2.1.145)。它必须与已核对的原始安装包 SHA-256 一致。官网版本页不可达时可使用 --deb。项目不包含搜狗二进制文件。
- 该版本的 SHA-256 为 `3111af17a6abddd80b856aa9c1f579a137d69f3d735ead936ddb6e5f08b59f3b`。其他未预置摘要的版本只接受官网配置指向的受限 HTTPS 来源或用户指定的本地文件，程序会显示实际摘要。可附加 `--sha256` 和独立取得的 64 位摘要进行比对。自行计算的摘要不能证明发布者身份。
- 只使用可信的本地安装包。APT 会以管理员权限执行包内的安装脚本。安装时会更新 APT 索引，并在模拟和正式安装中使用 `--no-remove`。

### 服务与还原

- Fcitx 以桌面用户身份运行。图形登录和 D-Bus 按需启动都指向 `fcitx-sogou.service`。进程退出后等待 3 秒重试，60 秒内最多启动 5 次。手动执行 systemctl stop 不会触发自动重启，新应用仍能通过 D-Bus 请求启动。
- 程序按需调整 `~/.profile`、`~/.xinputrc`、Fcitx 配置、用户级 D-Bus 服务和桌面启动项，保留已启用的其他输入法和已有的快捷键。遇到自定义启动脚本会提示检查。搜狗后台和守护进程由插件启动，避免桌面重复启动。只对已知存在兼容问题的 4.2.1.145 跳过 hxm 托盘插件，继续使用 hdm 和拼音引擎。
- 修改前在 `~/.local/state/ubuntu-tools/sogou/` 建立用户配置备份。启动检查失败会尝试回滚本次配置。手动还原需要输入 `RESTORE`，会覆盖相关文件此后的修改。还原不会卸载或降级 APT 软件包，也不会删除个人词库。
- 运行检查覆盖主进程、D-Bus、搜狗插件和后台服务。它不会向桌面模拟按键。实际应用能否上屏需在登录后验证。

查看本次开机的日志或解除频繁失败后的启动限制

```bash
journalctl --user -b -u fcitx-sogou.service -n 80 --no-pager
systemctl --user reset-failed fcitx-sogou.service
systemctl --user restart fcitx-sogou.service
```

### 开发自测

```bash
python3 -m unittest discover -s tests -v
```

测试使用临时目录和空的测试 deb，不会执行真实安装、重启桌面输入法或访问网络。项目代码采用 [MIT 许可证](LICENSE)，搜狗软件遵循其自身许可。
