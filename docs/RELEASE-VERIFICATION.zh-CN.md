# Pirten Native 1.0.0 验证记录

验证日期为 2026-12-29。环境为 Ubuntu 26.04.1 amd64、Linux 7.3.6、Python 3.14.4、Bubblewrap 0.11.1、Codex CLI 0.180.0 和 GNOME 50.1。系统提供 systemd 用户会话。实际用户上游 HTTP 代理为本机回环端口，诊断输出不包含代理凭据或真实 API Key。

## 结果

| 验证项 | 结果 | 范围 |
|---|---|---|
| 单元测试 | 通过，46 项 | 配置、网络策略、流量记账、更新签名、安装回滚、工作区、项目与可靠性保护 |
| 真实 Bubblewrap 检查 | 通过 | 独立命名空间、私有 HOME、只读系统挂载、无关凭据隔离、嵌套 Codex workspace-write |
| TUI 与子 Agent 工具声明 | 通过 | 真实 Codex CLI 配合本地模拟 WebSocket，原生共享子 Agent 开启时有 spawn_agent 声明，关闭时没有 |
| 只读审查 | 通过 | 两个独立审查会话依次运行，HOME 分离，工作区只读，无普通网站套接字，复核轮共用请求预算 |
| 自动面板和消息隐私 | 通过 | 六页切换、暂停与继续、终端状态恢复、显示与隐藏合成消息、日志不含合成正文 |
| 管理配置 TUI | 通过 | PTY 交互编辑、保存与取消、窄终端裁切、备份与终端恢复 |
| 工作卷和配额 | 通过 | tmpfs 上限、ENOSPC、信号退出提交、宿主并发修改冲突保护、Cargo 构建硬链接 |
| 后台任务控制 | 通过 | systemd 用户服务、状态、暂停、继续、停止、续跑和只读事件跟踪 |
| 升级、回滚、卸载 | 通过 | 临时 HOME 从已知 v0.4 安装升级、配对回滚、重装、未知文件拒绝、卸载后保留配置和副本 |
| 首次安装工具与隔离自检 | 通过 | 使用固定哈希 Ubuntu 软件包、真实 Bubblewrap、Codex 和 Rust 工具 |
| 本地评审归档 | 通过 | 归档内外摘要、执行位、源码复建、重复打包逐字节比较、额外文件排除、拒绝链接和覆盖 |
| 本机部署 | 通过 | 已安装的入口与源码构建一致。verify、--check、--doctor 通过，update status 显示未固定公钥、自动更新关闭 |
| 合成 Codex 编程任务 | 通过 | 双权限模式执行 shell、Python 单测、Git 独立提交、交接记录和补丁重放，源夹具未改变 |
| 本机白名单网络诊断 | 通过 | 已加载 27 个精确域名。通过当前回环代理抽测 Pirten 和 GitHub TLS、GitHub、Go、npm、PyPI、Rust 下载目标及可见重定向 |
| 真实 Pirten API 模型请求 | 未执行 | 未读取或输入真实 API Key，使用模拟 API 完成其余测试 |
| 专用 Mihomo Fake-IP 集成环境 | 未验证 | 代理远端 DNS 和网络策略单测已覆盖，未在独立 Mihomo Fake-IP 测试实例上实测 |
| 外部安全审计 | 未执行 | 需要独立审查者和审计范围 |

## 安全解释

这些结果证明特定主机上的受控模拟和集成路径按预期运行。它们不证明生产 API 的长时稳定性、实际计费准确性或其他发行版与架构兼容性。

网站代理端远程解析时，宿主端无法独立读取代理最终连接的 IP。白名单仍按请求域名和 TLS SNI 匹配，代理服务及其 DNS 结果属于信任边界。代理不可用时配置禁止静默回退直连。

自动里程碑的 Codex 全权限仍限制在 Bubblewrap 视图内，但可破坏其可写工作副本。默认交付手册建议 `--workspace-write`。项目过滤无法识别全部嵌入式秘密，所有模型或网站输出仍应先审阅。


## 复测入口

在仓库根目录或评审包内的 `source/` 执行。先运行 `python3 -I build.py`。Ubuntu 版本、固定工具路径和本机依赖见[使用指南](USER-GUIDE.zh-CN.md)。集成测试调用本机已安装的 CLI、bwrap 和 Rust 辅助工具，服务及终端测试还需实际用户会话。模型响应由临时夹具生成，测试不要求生产凭据。

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
python3 -I tests/sandbox.py plain
python3 -I tests/sandbox.py plain hide scope
python3 -I tests/terminal.py
python3 -I tests/manage.py
python3 -I tests/interactive.py
python3 -I tests/isolated.py
python3 -I tests/quota_volume.py
python3 -I tests/service.py
python3 -I tests/programming.py
python3 -I tests/install.py --check
python3 -I tests/release.py
```

本次安装测试分别给 `tests/install.py` 传入 `--rust-debs` 和 `--check`，以及 `--rust-debs` 和 `--legacy`。两个路径参数各自接受真实的固定包目录、已识别的 0.4.0 入口文件。历史安装文件不随归档提供。已配置工具的本机可省略 `--rust-debs`。

部署后在宿主终端执行 `pirten-native verify`、`pirten-native --check` 和 `pirten-native update status`。允许访问公开目标时再执行 `pirten-native --doctor`。网络测试只检查配置中具备必要域名的测试项，结果不代表每个站点都单独验证过。
