# mac-display-shortcuts

**macOS 多显示器一键「仅主显示器 / 恢复多显示器」切换工具（零配置、换屏自适应、无第三方依赖）**  
**Zero-config, hardware-verified one-click toggle between "Main Display Only" and "Multi-Display" on macOS.**

---

## 背景与功能 / Overview

在多显示器 Mac 工作台或使用远程桌面（如 UU 远程、RustDesk、Parsec、Moonlight、macOS 屏幕共享）时，经常需要一键关闭所有副屏（仅保留主屏，无需拔线），用完后再一键恢复原有的多屏分辨率、高刷（120Hz/144Hz+）、HiDPI 缩放、旋转角度和排列位置。

When using a multi-monitor Mac setup—especially over remote desktop sessions (UU Remote, RustDesk, Parsec, Moonlight, Screen Sharing)—you often want a single shortcut to software-disable all secondary monitors without unplugging cables, and later restore your exact multi-monitor arrangement.

### 核心特性 / Key Features

- **通用零配置（2 / 3 / 4+ 屏幕通用）**：无需手写显示器 UUID 或序列号。首次点击「仅主显示器」或安装时自动采集当前多屏拓扑。
- **换屏 / 换接口自适应**：更换新显示器、增减屏幕、在系统设置中调整分辨率/刷新率/排列位置，或将同一台显示器换插到另一个雷雳/USB-C/HDMI 接口，均自动识别并更新配置，不再因旧硬件指纹失效而报错。
- **完整保留高刷与 HiDPI**：原生支持 60Hz / 120Hz / 144Hz / 240Hz 等自定义刷新率、HiDPI 缩放、色深、旋转（0°/90°/180°/270°）与坐标原点 `(x, y)`。
- **严格硬件身份核验与主屏保护**：绝不盲信可能漂移的 `CGDirectDisplayID` 数字编号；每次操作均在 Python 与原生 C 层双重核验硬件身份并禁止关闭主屏；同样支持两台 EDID 序列号相同的同款显示器。
- **零第三方依赖**：使用 macOS 自带 `/usr/bin/python3` 与 `clang` 编译的轻量原生组件（CoreGraphics + 动态加载 SkyLight / CoreDisplay / MonitorPanel），无需安装 Homebrew 或 `displayplacer`（若本机已装 `displayplacer`，亦支持作为可选后备）。
- **幂等与容错保护**：重复点击「仅主显示器」绝不覆盖已保存的多屏恢复记录；状态文件采用 `mkstemp + fsync + os.replace` 原子写入；文件锁防止并发双击冲突；批量唤醒遇到 macOS `1001` 错误时自动降级为逐台隔离唤醒。

---

## 快速安装 / Quick Start

系统要求 / Requirements:
- macOS 12+（Apple Silicon M1–M6 & Intel 均支持）
- Xcode Command Line Tools (`xcode-select --install`)

```zsh
git clone https://github.com/369di-cmyk/mac-display-shortcuts.git
cd mac-display-shortcuts
./install.zsh
```

安装完成后，桌面会自动生成两个快捷脚本：
- **`仅主显示器.command`** — 自动保存最新多屏布局并关闭所有在线副屏，仅保留主屏。
- **`恢复多显示器.command`** — 唤醒所有副屏并恢复分辨率、刷新率、HiDPI、旋转与排列坐标。

> 如需单键切换（适合绑定快捷键 / Raycast / Alfred / 快捷指令 / Stream Deck），可运行：
> ```zsh
> ./install.zsh --with-toggle
> ```
> 这会额外生成 **`切换多显示器.command`**。

---

## 命令行用法 / CLI Usage

默认运行目录位于 `~/Library/Application Support/MacDisplayShortcuts`（可通过环境变量 `MAC_DISPLAY_SHORTCUT_HOME` 自定义）：

```zsh
BASE="$HOME/Library/Application Support/MacDisplayShortcuts"

# 查看当前显示器硬件枚举与已保存配置 / Show current inventory & saved profile
/usr/bin/python3 "$BASE/display_shortcuts.py" status

# 输出 JSON 状态 / JSON output
/usr/bin/python3 "$BASE/display_shortcuts.py" status-json

# 仅保留主屏（自动更新多屏快照并关闭副屏）/ Main display only
/usr/bin/python3 "$BASE/display_shortcuts.py" disable

# 恢复全部显示器与布局 / Restore all displays & layout
/usr/bin/python3 "$BASE/display_shortcuts.py" restore

# 单键自动切换（有副屏在线则关闭，否则恢复）/ Smart toggle
/usr/bin/python3 "$BASE/display_shortcuts.py" toggle

# 手动保存当前在线多屏布局（不关闭显示器）/ Explicitly snapshot current layout
/usr/bin/python3 "$BASE/display_shortcuts.py" save
```

---

## 换显示器或改布局后需要手动配置吗？ / What If I Replace a Monitor?

**完全不需要手动改配置：**

1. **换上了新显示器 / 调整了排列或刷新率**：在多屏均点亮的状态下，像平时一样直接双击 **`仅主显示器.command`**（或 **`恢复多显示器.command`**），程序会自动检测新硬件组合并更新 `profile.json`。
2. **某台副屏临时断电或线松了**：点击 **`恢复多显示器.command`** 时，程序会先唤醒其余正常连接的副屏，**同时保留未通电副屏的配置不丢失**，并弹窗提示哪台显示器未检测到。若你已永久撤掉某台副屏（例如从三屏改为双屏），只需在当前双屏点亮时点击一次 **`仅主显示器.command`**（或运行 `save`），配置即自动切换为双屏。
3. **同一台显示器换了接口**：由于底层按 `(vendor, model, serial)` 硬件指纹核验并通过原生接口直接定位屏幕，即使更换接口导致 macOS 重新分配 `UUID` 或 `DisplayID`，也能无缝恢复并自动刷新 `UUID`。

---

## 开发与测试 / Development & Testing

```zsh
# 编译原生组件并运行全部隔离单元测试 + Shell 语法检查
make test
```

卸载 / Uninstall:

```zsh
# 移除桌面快捷方式与程序二进制（保留已保存的布局和日志）
./uninstall.zsh

# 彻底移除所有文件与配置
./uninstall.zsh --purge
```

---

## 隐私说明 / Privacy

本仓库不包含任何个人硬件序列号、显示器 UUID 或运行日志。运行期自动生成的 `profile.json`、`disabled_state.json` 与 `display_shortcuts.log` 仅保存在你本机的 `~/Library/Application Support/MacDisplayShortcuts/` 目录中，并已在 `.gitignore` 中排除。

---

## License

[MIT License](LICENSE)
