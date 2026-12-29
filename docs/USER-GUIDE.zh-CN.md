# Pirten Native 1.0.0 使用指南

在宿主终端运行以下命令。原项目只作为复制来源。开始前请确认你有权把副本中的内容交给所用模型和允许的网站。

## 先选工作方式

| 需要做什么 | 命令 | 影响范围 |
|---|---|---|
| 打开上次副本，边看边操作 | `pirten-native` | Codex 原生 TUI，工作区写入，自动审批 |
| 人工处理审批 | `pirten-native --manual-review` | 本次交互会话 |
| 本地选项目或改设置 | `pirten-native manage` | 不启动模型，不读取密钥 |
| 前台完成一个目标并复核 | `pirten-native --loop --workspace-write --isolated-agents 2` | 显示轮次和审查进度 |
| 关掉终端继续工作 | `pirten-native start --workspace-write --isolated-agents 2` | 临时 systemd 用户服务，须有可用的密钥环条目 |
| 查进度或用量 | `pirten-native status`、`pirten-native usage --domains` | 后台状态、最近一次自动和交互会话的计数 |

**权限提醒**　交互模式保持 Codex 的 `workspace-write`。前台 `--loop` 和后台 `start` 省略 `--workspace-write` 时，主 Agent 在 Bubblewrap 内使用 `danger-full-access`，无需逐次审批。它可以删除副本、占用宿主资源、消耗 API 额度，或将内容发送到获准的服务。建议先用表中的受限命令。恢复任务会沿用旧任务权限。

## 首次安装与升级

适用环境为 Ubuntu 26.04 amd64、系统 Python 3.14、Bubblewrap、Git、GCC、CA 证书和 systemd 用户会话。已验证 Codex CLI 0.180.0。入口从 `~/.local/bin`、`/usr/local/bin` 或 `/usr/bin` 查找 Codex 的 ELF 或 npm 包。另需以下本机依赖。

- 系统 Python 隔离模式可导入 websockets 15、cryptography 和 urllib3 2.x。桌面密钥环需 GI Secret 及解锁的 Secret Service，通知需 `notify-send`。
- Node 在 `/usr/local/bin/node`，npm 在 `/usr/local/lib/node_modules/npm`，Go 在 `/snap/go/current`。Rust 1.93 需 `/usr/bin/cargo`、`/usr/bin/rustc`、`/usr/lib/rust-1.93`。
- 已有经核验的 Rust 辅助程序，或系统目录包含匹配的 rustfmt 和 Clippy，可直接安装。缺少时按下节指定两个 .deb。安装程序不会联网下载或执行维护脚本。

从可信渠道取得归档，单独核对来源。包旁边的摘要只用于检测文件差异。进入存放归档的目录后，在新的空目录解压。命令按顺序执行，任何校验失败都先停止。

```bash
sha256sum -c Pirten-Native-1.0.0.zip.sha256
dest=$(mktemp -d "$HOME/pirten-release.XXXXXXXX")
unzip -q Pirten-Native-1.0.0.zip -d "$dest"
cd "$dest/Pirten-Native-1.0.0"
sha256sum -c SHA256SUMS
./pirten-native --version
```

若其他解压工具丢失了执行位，核对校验和后执行 `chmod 700 ./pirten-native`。请从独立的可信发行目录运行安装器，勿放在项目副本中。先退出使用中的会话，等后台任务结束。下面两条按需选一条。

| 场景 | 命令 |
|---|---|
| 首次安装或重复安装同一文件 | `./pirten-native install` |
| 从已识别的旧版升级并备份旧程序和配置 | `./pirten-native install --replace` |

未知入口、未经识别的旧脚本、同版本不同内容以及降级会被拒绝。内置的旧版识别只覆盖一份已核对摘要的 0.4.0 程序。安装不改系统网络或软件包。若命令找不到，请直接用 `"$HOME/.local/bin/pirten-native"`，并检查 PATH。

### 首次安装缺少 Rust 工具

如果 Ubuntu 仓库仍提供固定版本，可在发行目录用普通用户下载。仅以下下载步骤会访问软件源。如果软件源已移除该版本，请从可信的 Ubuntu 归档取得同一版本，保留安装器哈希校验。包内不附带第三方二进制。

```bash
debs=$(mktemp -d "$HOME/pirten-debs.XXXXXXXX")
(
  cd "$debs" && apt-get download 'rustfmt-1.93:amd64=1.93.1+dfsg-0ubuntu6' 'rust-1.93-clippy:amd64=1.93.1+dfsg-0ubuntu6'
)
./pirten-native install --rust-debs "$debs"
```

升级时可额外传入 `--replace`。程序按源码中的 `src/pirten_native/toolchain.py` 的固定摘要核对两个包、四个工具和版权文件。已安装工具被改动时先排查原因，安装器不会自动覆盖它们。

### 安装后核验

```bash
pirten-native --version
pirten-native verify
pirten-native config validate
pirten-native --check
pirten-native --show-config
pirten-native --doctor
```

`verify` 只接受已安装的入口，核对安装记录、依赖、Rust 工具和配置格式。`--check` 在空测试副本中验证隔离、拒绝规则、Codex 嵌套工作区及开发工具。`--doctor` 会额外进行 TLS 探测和公开仓库访问。上述检查都无需真实密钥。TLS 成功无法证明账户、模型、额度可用。

## 如何开始和切换项目

首次建议先生成副本。把路径换成需要开发的独立项目。检查输出中给出的完整副本路径，再替换示例编号。

```bash
pirten-native --prepare --workspace "$HOME/Projects/demo"
pirten-native projects list
pirten-native --resume --workspace "$HOME/PirtenCopies/project-abcdefgh"
```

`--prepare` 不启动模型，也不更新默认副本。若已确认项目可供处理，直接运行 `pirten-native --workspace "$HOME/Projects/demo"` 会从原目录创建**新副本**并启动。再次运行会再次复制。已有修改请用无参数启动、`--resume` 或别名。

```bash
pirten-native projects name demo project-abcdefgh
pirten-native projects use demo
pirten-native --project demo
```

`projects forget demo` 只解除别名。管理多份副本时建议为后台、检查点和用量命令加 `--project demo`。交互时输入 `/exit` 退出。下次打开保留副本文件，临时 HOME、进程、工具缓存和对话会重新创建。

复制时跳过 .git、*.git、构建缓存、已知凭据、链接、特殊文件与嵌套挂载等，上限为十万项、2 GiB。继续副本会重新检查归属、权限、敏感文件名及链接指向。仅接受能在同一副本的 `clashtui/target` 内核实所有名字的构建硬链接。过滤无法识别源码中所有秘密。原项目不会自动收到修改。

## 密钥与网络

在宿主交互终端执行 `pirten-native --save-key`，仅在隐藏输入提示中输入真实值。前台可用 `--ask-key` 临时输入，不读取或覆盖已有条目。`--forget-key` 删除桌面密钥环中的 Pirten 条目，不会在服务端撤销密钥。不要把密钥写入参数、目标、配置、聊天或项目文件。

沙盒只见自己的回环网络。内部本地代理经私有 Unix 套接字连接宿主转发器，再按路由访问 Pirten 或允许的 HTTPS 网站。沙盒只得到 API 占位符。API 转发器限定目标与请求路径并验证上游 TLS。网站转发器检查 CONNECT 目标、443 端口和 TLS SNI，不解密网页内容。每个新的重定向连接须重新获准。

默认文件为 `~/.config/pirten-native/network.toml`。`--init-config` 只创建缺失的默认文件。旧配置可用 `config validate` 确认格式，再运行 `config migrate`。保存时会备份原文件并按模板重建中文注释，新会话生效。

| 项目 | 使用建议 |
|---|---|
| groups、domains | 取并集。预设 github、go、npm、pypi、rust。两项留空只开 API。域名精确匹配，不接受 IP、通配符、端口或 URL |
| proxy.mode、proxy.url | auto 配非空 URL 时只测该地址。留空时按代理环境、GNOME 手动设置和回环 7890 探测并实际验证 TLS。proxy 需要明确 URL。direct 仅走本地解析 |
| URL 格式 | http、https、socks5、socks5h，限 127.0.0.1 或 localhost 加端口，禁止携带认证信息。新配置模板默认填写 HTTP 回环 7890 |
| proxy.remote_dns | Fake-IP 下保留 true，由可信代理解析。false 在本地检查公网 IPv4 并向代理提交该地址。直连始终使用本地解析 |
| proxy.fallback_direct | 建议 false。true 仅允许 auto 路由在启动探测失败时尝试直连。运行中断线不会换路 |
| routing.pirten、routing.web | 分开选择 auto、proxy 或 direct。auto 继承 proxy.mode，proxy 强制代理。直连可能仍受系统 TUN 影响 |

代理端解析时，宿主无法独立确认最终 IP。只选可信代理。直连和本地解析会拒绝非公网地址，包括 Fake-IP、回环和共享地址。文件中未知配置项会被拒绝。禁止放宽 TLS 和私网限制。

### 离线管理中心

`pirten-native manage` 打开四页管理中心。按 1–4 或 Tab 切换项目、网络、资源和预算，方向键或 j/k 选择。项目页按回车设为默认，N 改名，D 解绑别名，确认后立即生效。配置页按回车编辑，Ctrl+U 清空，Esc 取消输入，S 确认保存全部，R 放弃编辑并重载，Q 退出。有未保存设置时会先询问。

```bash
pirten-native config validate
pirten-native config backups
pirten-native --check-network
```

`config set` 会实际修改指定字段，例如 `pirten-native config set budget.requests_per_round 60`。列表字段一次替换整项。`pirten-native config restore 完整备份文件名` 会立即把默认配置恢复到该版本，并备份当前有效配置。配置已损坏时先保留损坏文件，再根据已核对的备份修复。项目内配置不能作为宿主网络配置。

## 多轮任务与 Agent

前台 `--loop` 启动 Pirten 进度面板，内部按轮调用 Codex exec。普通 `pirten-native` 才显示原生 Codex 交互界面。以下命令沿用已选副本，限定请求数，开启两名独立审查员。

```bash
pirten-native --loop --workspace-write --isolated-agents 2 --max-rounds 8 --requests-per-round 60 --max-requests 240
```

在目标提示出现后粘贴一行，最多 2000 个可打印字符。示例目标如下。

> 核对项目指南和现有测试，只修复一个已复现的问题。先新增失败用例，再做最小修改并运行相关测试。在 HANDOFF.md 记录改动、命令、结果和未覆盖项。复核通过后停止，遇到需要真实凭据或外部发布的步骤立即报告阻塞。

每轮新建会话，交接依赖副本中的 HANDOFF.md。默认 8 轮，范围 2–30，复核和中断的轮次也计入。交接缺失或重复会停止。连续三轮无新文件状态或在近期状态间往返会触发保护。前台复核通过后等待新目标，按空回车退出。等待时宿主进程仍持有本次密钥。复核通过只代表模型给出结论，交付前请自己检查证据。

| 模式 | 谁来工作 | 边界 |
|---|---|---|
| 不加 Agent 选项 | 主 Agent 开发，自动模式另起会话复核 | 不启用共享子 Agent |
| `--subagents 2` | 由 Codex 决定何时委派，可用于交互或自动模式 | 共用工作区、权限、资源和预算，分工约定无法强制只读 |
| `--isolated-agents 2` | 复核阶段启动独立只读审查 Agent | 可与 `--subagents` 同时使用，复核 Agent 只能读取副本，不修改文件 |
| `--isolated-agents 2` | 仅自动复核轮，在主复核前依次检查行为和错误路径。第 3、4 位关注安全隐私及兼容维护 | 各自独立 HOME、只读副本、无普通网站套接字，仍能通过受限 API 报告结果，共享复核轮预算 |

两个选项可以同时使用，单独加选项不填数字时取 2，可选 1–4。共享子 Agent 参与开发并共用工作副本，独立审查 Agent 在复核轮只读挂载副本。只读审查要求修正会阻止本次通过，无法核实会中止。审查过程中同样可能把代码交给模型。

### 查看消息和后台进度

前台按 1–6 查看总览、Agent、消息、Git、资源、设置。设置页只读。a 切换消息和总览，j/k 或方向键翻页，g 回到最新，P 请求轮末暂停或继续，Q 或 Ctrl+C 停止。可用 `--plain` 切换滚动输出，`--no-messages` 隐藏终端摘要。子任务有时只报告状态或由主 Agent 转述。屏幕仍可能出现项目内容。

```bash
pirten-native start --workspace-write --isolated-agents 2 --max-rounds 8
pirten-native status
pirten-native attach
```

后台服务启动后还要完成网络、隔离及密钥环检查。systemd 接手后请再查状态。关闭终端不影响任务，注销或重启可能中断。后台完成本目标即退出，没有开机自启。`attach` 只跟踪状态事件，Ctrl+C 仅退出查看。前台与后台的自动任务默认尝试发送固定文字桌面通知，`--no-notify` 可关闭，`--test-notify` 可测试通知提交。

| 操作 | 命令 |
|---|---|
| 当前轮结束后暂停、继续运行中的服务 | `pirten-native pause`、`pirten-native resume` |
| 停止后台任务，保留已保存结果和未完成记录 | `pirten-native stop` |
| 续跑已退出的任务 | `pirten-native start --continue` 或 `pirten-native --loop --continue` |
| 已用尽轮数，需要提高总上限 | `pirten-native --loop --continue --max-rounds 12` |

每个副本最多一个活动任务和一份未完成目标。目标以 0600 权限暂存于宿主的 .session.json 文件，通过复核后移除。输入 NEW 后提交新目标会替换未完成记录。续跑沿用旧权限、Agent 配置和已消耗预算，不能恢复进程或原聊天。检查点后有变更时会先回到开发阶段。

## 用量、资源与故障处理

`pirten-native usage --domains` 显示最近一次自动和交互会话的域名及双向字节数。流量按 API 消息体和网站隧道计，不含所有网络开销。默认每轮 90 次，单个里程碑 720 次。HTTP 上游尝试含重试，WebSocket 按客户端数据消息计，子 Agent 共用额度。`--max-tokens` 和 `--max-cost-cents` 根据用量报告停止后续请求，缺失报告、在途请求、缓存价格等会影响准确度。启用估价前先按同一币种填写每百万输入和输出 Token 的单价，单位为分。服务商账单以服务端记录为准。

宿主对连接失败或 HTTP 429、502、503 最多追加两次尝试。已开始的流式响应、发送结果不明的断开和认证失败不会由转发器重放。WebSocket 重连由 Codex 管理。

新配置模板按每个 Bubblewrap 的 systemd 用户 scope 限制内存 8192 MiB、交换空间 1024 MiB、CPU 400% 和任务数 1024。旧配置实际值以 `--show-config` 为准。工作副本默认直写，宿主剩余空间警戒值 2048 MiB。`--disk-mib 1024` 可为本次任务启用 1024 MiB tmpfs 工作卷，范围 64–8192 MiB，含已有文件和构建输出。每轮结束核对后保存。空间不足、异常断电、强杀或校验失败可能丢失尚未保存的工作。该限制不包括宿主检查点、补丁和日志。

| 退出状态 | 处理 |
|---|---|
| 20–24 | 依次对应阻塞、调用失败、结果格式异常、超时、交接异常。先核对日志和 HANDOFF.md |
| 26、27 | 轮次不足或无进展。先核对实际差异和阻塞原因，再决定是否续跑 |
| 28 | 后台无法使用密钥环条目。解锁桌面密钥环或在私人终端保存 |
| 29 | API 预算到限或用量记录写入失败。运行 usage，确认原因和费用后再显式调整总上限 |
| 30 | 磁盘保护触发。检查空闲空间、工作卷大小和冲突时保留的独立副本 |
| 130 | 中断。核对已经保存的文件和检查点，不要假定本轮完成 |

## 检查点与交付

先退出占用该副本的会话。自动模式启动前和交接成功后创建宿主检查点。交互修改需要手动建立基线及结束快照。使用 `checkpoint list` 的真实编号替换示例。

```bash
pirten-native checkpoint create
pirten-native checkpoint list
pirten-native diff --from abc1234 --to def5678
pirten-native export --from abc1234 --to def5678
```

不指定范围时只比较最新两个检查点。`diff --patch` 在终端显示正文。`checkpoint restore abc1234` 新建副本，不覆盖原副本。宿主快照忽略 Git 历史、依赖缓存、链接等，不能代替完整备份。导出目录为 `~/.local/share/pirten-native/exports/`。工具用独立索引验证文本补丁重放，遇到二进制、超过限制或疑似凭据会拒绝。请审阅文件后再按原项目流程合并。在宿主机直接执行副本中的脚本或 Git 钩子会超出沙盒边界。

## 版本维护与回滚

`pirten-native update status` 可查看当前版本、自动更新开关和信任状态。更新只查看私有目录 `~/.local/share/pirten-native/updates/inbox/` 下的 release.json、release.sig 和 pirten-native，不联网下载。当前没有经独立可信渠道确认的官方 Ed25519 公钥。请保持自动更新关闭，不要信任随候选包提供的公钥。已独立固定公钥的部署可使用 `update check` 只校验签名和文件，`update apply` 切换到新版。手动安装本地归档需要另行核实来源。

**运行 `pirten-native rollback` 会立即恢复上一版程序及配套网络配置。** 先退出所有会话，用 `pirten-native rollback --help` 查看说明。若升级后改过配置，默认会拒绝覆盖。仅在确认要恢复旧设置时使用 `pirten-native rollback --restore-config`，程序会先备份当前有效配置。回滚会关闭自动更新。回到 0.4.0 后使用 `--version` 和 `--check` 核对。要再升级，从已校验的发行目录运行 `./pirten-native install --replace`。

`pirten-native uninstall` 只预览。`pirten-native uninstall --yes` 备份后移除入口，保留配置、工作副本、工具、检查点、日志与密钥环。需要删除已保存的密钥时，请在卸载前自行执行 `--forget-key`。

参阅[安全边界](../SECURITY.md)和[验证记录](RELEASE-VERIFICATION.zh-CN.md)。
