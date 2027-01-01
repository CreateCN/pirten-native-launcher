> [!CAUTION]
> 已被GPT气晕，本项目不再维护
# Pirten Native Launcher

[MIT License](LICENSE) · Ubuntu 26.04 amd64 · Python 3.14 · v1.2.0

An unofficial launcher for Codex CLI with Pirten. It runs each session in Bubblewrap, edits a separate project copy and routes HTTPS through a host-side allowlist.

适用于 Ubuntu 26.04 amd64 的本地 Codex 启动器。程序使用 Bubblewrap、宿主受限转发器和独立工作副本。不会自动把修改写回源项目。本项目由社区独立维护，未经 Pirten 或 OpenAI 官方背书。v1.1.0 的协作开发和 TUI 验收结果见验证记录。

[中文操作手册](docs/USER-GUIDE.zh-CN.md) · [v1.1 验证记录](docs/V1.1-VERIFICATION.zh-CN.md) · [安全边界](SECURITY.md) · [版本变化](CHANGELOG.md) · [后续计划](ROADMAP.md)

## 系统兼容性

**v1.1.0 仅在 Ubuntu 26.04.1 amd64 桌面上完成实测。** Windows 和 macOS 均不支持原生运行。判断虚拟机能否安装时，请查看 Linux 客体的架构。

| 运行环境 | 当前状态 | 条件与限制 |
|---|---|---|
| Ubuntu 26.04.1 amd64 | 已实测 | GNOME 50.1 / Wayland、Linux 7.3.6、Python 3.14.4、Bubblewrap 0.11.1、Codex CLI 0.180.0。详见[验证记录](docs/RELEASE-VERIFICATION.zh-CN.md)。 |
| 其他 x86_64 Linux，如 Debian、Fedora、Arch Linux | 理论可移植 | 需核对动态加载器、工具链路径及 Rust 辅助包，可能需要修改安装器和挂载配置。 |
| Windows 原生环境、WSL 1 | 不支持 | 当前隔离方案依赖 Linux 内核命名空间与 Bubblewrap。 |
| Windows + WSL 2 中的 Ubuntu amd64 | 理论可行，未实测 | 需在 WSL 2 内验证非特权命名空间、Bubblewrap、systemd 用户会话和工具链。 |
| macOS 原生环境 | 不支持 | 当前版本没有 macOS 原生隔离实现。 |
| Mac 上的 Ubuntu amd64 虚拟机 | 理论可行，未实测 | 在 Linux 客体内安装和运行。Apple Silicon 上的 ARM64 客体无法通过当前安装器的架构检查。 |
| ARM64 Linux（含物理机及虚拟机） | 不支持 | 安装器要求 x86_64，沙盒加载器路径和内置工具包校验也针对 amd64。 |

安装器会检查 Linux、x86_64、系统 Python 3.14 和[固定依赖路径](docs/USER-GUIDE.zh-CN.md)。默认资源限制和后台任务需要 systemd 用户会话。后台任务还需要已解锁的 Secret Service 密钥环。桌面通知需单独验证。

在未实测的环境中，安装后先运行 `pirten-native verify` 和 `pirten-native --check`。若隔离检查失败，请停止使用并排查原因，保留宿主安全策略。

## 从 GitHub 源码开始

先核对[系统依赖和工具路径](docs/USER-GUIDE.zh-CN.md)。当前版本对 Ubuntu 工具链布局有明确要求。以下命令从源码构建，查看版本并运行单元测试。

```bash
git clone https://github.com/CreateCN/pirten-native-launcher.git
cd pirten-native-launcher
python3 -I build.py
./dist/pirten-native --version
PYTHONPATH=src python3 -m unittest discover -s tests
```

确认来源、依赖和测试结果后，首次安装可执行 `./dist/pirten-native install`，再运行 `pirten-native --check`。首次打开项目使用 `pirten-native --workspace "/path/to/project"`，以后运行 `pirten-native` 即可继续最近的副本。

**权限提醒**　自动模式 `--loop` 和 `start` 默认允许 Agent 在外层沙盒内完全操作。建议显式添加 `--workspace-write`。允许的网站和模型服务可以接收项目数据。请先审阅工作副本和[安全边界](SECURITY.md)。

## 从本地打包的 ZIP 安装

GitHub 自动生成的源码 ZIP 请按上方源码步骤构建。以下步骤适用于 `release.py` 生成并已解压的归档。

首次部署请先查阅操作手册的系统依赖和校验步骤。在可信发行目录中核对文件，然后用普通用户安装。缺少 Rust 辅助工具时，按手册传入固定版本的 Ubuntu 软件包目录。安装器不会联网拉取依赖。

```bash
sha256sum -c SHA256SUMS
./pirten-native install
pirten-native verify
pirten-native --check
pirten-native --show-config
```

升级已识别的旧版本需在发行目录运行 `./pirten-native install --replace`。核对网络策略后运行 `pirten-native --doctor` 测试公开 HTTPS 站点。该命令不请求生产模型。

## 日常使用

### 简短命令

日常自动开发可以使用下面的短写法。路径可以直接放在命令末尾。

```bash
pirten-native --auto -w "$HOME/Projects/MeshTUI" -W -s 3 -r 12
pirten-native --auto "$HOME/Projects/MeshTUI" -W -s 3 -u --max-requests unlimited
pirten-native -c
```

`--auto` 等同于 `--loop`，`-u` 和 `--infinite` 等同于 `--unlimited-rounds`。短别名只减少输入，不改变隔离、网络白名单或预算规则。

首次将示例目录换成自己的源项目。`--prepare` 只创建过滤后的副本，未更改默认项目。用返回的实际副本编号替换下方示例，先审阅副本再打开。

```bash
pirten-native --prepare --workspace "$HOME/Projects/demo"
pirten-native --resume --workspace "$HOME/PirtenCopies/project-abcdefgh"
```

| 任务 | 命令 |
|---|---|
| 在 Codex 原生 TUI 打开最近副本 | `pirten-native` |
| 在离线管理中心选副本、编辑默认设置 | `pirten-native manage` |
| 运行一个受限里程碑，启用两个开发子 Agent 和两次独立只读审查 | `pirten-native --loop --workspace-write --subagents 2 --isolated-agents 2 --max-rounds 8` |
| 继续上次未完成的里程碑，沿用原权限和已用预算 | `pirten-native --loop --continue` |
| 后台运行，需已解锁的桌面密钥环及保存条目 | `pirten-native start --workspace-write --max-requests 240` |
| 观察状态和用量 | `pirten-native status`、`pirten-native attach`、`pirten-native usage --domains` |
| 交付前检查变更 | `pirten-native checkpoint list`、`pirten-native diff`、`pirten-native export` |

**权限与费用**　交互会话默认使用 workspace-write。自动模式 `--loop` 和 `start` 省略 `--workspace-write` 会在外层隔离内使用完全权限。共享子 Agent 可写同一个副本。获准服务可能收到项目内容。请求计数和估价不保证服务商实际扣款上限。只在宿主隐藏提示中输入密钥。不要将密钥放入配置、提示词、命令行或项目。

**维护**　默认配置在 `~/.config/pirten-native/network.toml`。签名更新只检查本地收件箱，默认关闭，当前未提供可信的官方公钥。用 `pirten-native rollback --help` 查看恢复选项。直接运行 `pirten-native rollback` 将立即恢复上一版本和配套配置。`pirten-native uninstall` 只预览，`uninstall --yes` 备份后移除入口，保留用户数据。

## 从源码重建

请在独立仓库根目录或归档解压后的 `source/` 运行。构建不会替换已安装的入口。依赖由系统 Python 3.14 提供，版本范围见 pyproject.toml。独立运行集成测试还需要本机已配置相应工具及 systemd 用户会话。执行前先审阅测试源码。

```bash
python3 -I build.py
dist/pirten-native --version
PYTHONPATH=src python3 -m unittest discover -s tests
```

从归档中的 `source/` 构建后，可以执行 `cmp dist/pirten-native ../pirten-native` 对比可执行文件。测试命令和未覆盖范围见[验证记录](docs/RELEASE-VERIFICATION.zh-CN.md)。仓库和归档均不含个人网络配置、API 凭据、运行日志、项目副本或更新签名私钥。

## 本地评审归档

在仓库根目录或已解压的 `source/` 运行 `python3 -I tests/release.py` 验证打包过程。运行 `python3 -I release.py ./dist-review` 会在一个必须尚不存在的目录生成 ZIP 和同名 .sha256 文件。脚本只收录列明的文档、许可证、源码、测试和从这些源码构建的入口，不联网、不发送邮件、不签名。打包前请检查改动，打包后独立确认归档来源和摘要。

## 许可与来源

本项目源于 Pirten 原生启动脚本的使用场景，现以独立 Python 启动器维护。项目自有代码与文档采用 [MIT 许可证](LICENSE)，分发时请随附版权声明和许可全文。Codex CLI、Bubblewrap、Rust 工具及其他第三方依赖各自遵循其原有许可。项目不附带 API 账户或服务授权。
