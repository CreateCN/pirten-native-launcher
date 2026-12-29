# Roadmap

## 1.0.0 release scope

The local Ubuntu 26.04 amd64 implementation is consolidated at version 1.0.0. The release covers isolated CLI sessions, filtered working copies, host-mediated allowlisted networking, local API-key use through the desktop keyring, multi-round milestones, independent read-only review agents, TUI and message display, background jobs, notifications, retry and no-progress guards, checkpoints, quota-backed work volumes, patch review, local install/verify/rollback, and opt-in offline signed update verification.

Release readiness is based on the tests listed in the handoff and manual. It is not a claim of external security certification or provider-side production validation.

## Follow-up gates

1. Obtain an independently verifiable release-signing key and publish its fingerprint through a separate trusted channel before enabling signed updates for general users.
2. Run an independent review of the Bubblewrap mount and namespace policy, network broker, configuration parser and installer recovery paths.
3. Add a clean-machine installation matrix for supported Ubuntu point releases and verify dependency provenance and upgrade behavior.
4. Validate production API streaming, provider errors and billing behavior with explicit test credentials and spending limits. Keep these checks separate from ordinary CI.
5. Define a public security contact, supported-version policy and disclosure process before broad distribution.

These are release gates for broader distribution. They do not silently change the current local isolation policy or enable network access.


## 1.1.0 · 协作开发与 TUI 可用性

目标是让多轮开发更容易观察、暂停、恢复和审查，同时保留 1.0.0 的 Bubblewrap 隔离、网络白名单、工作副本和故障保护。v1.1 不默认扩大宿主挂载、网络目标或 Agent 权限。

### M1 · 子 Agent 协作基础

- 增加 `--subagents N` 与独立复核 Agent 的组合配置，明确开发 Agent、只读审查 Agent 和主 Agent 的职责。
- 为每个 Agent 显示角色、状态、轮次、耗时、请求数和失败原因。
- 增加独立预算与总预算的硬上限，子任务失败时主任务可以继续或安全停止。
- 禁止子 Agent 修改主交接文件、密钥、宿主配置和未分配文件。
- 验收条件包括并行创建、异常退出、取消、超时、重复委派、预算耗尽和文件冲突回归。

### M2 · TUI 信息架构重做

- 顶部固定显示里程碑、阶段、轮次、运行时间、权限级别和网络状态。
- 将总览、Agent、消息、Git、资源、设置改为可搜索的侧栏或标签页，并支持窄终端降级为单列布局。
- 增加 Agent 状态表、当前活动命令、最近错误和等待原因，不让重要信息只出现在滚动消息中。
- 消息页支持主 Agent、子 Agent、复核 Agent、系统事件筛选和关键字搜索。
- Git 页显示当前副本、检查点、未提交路径和验证状态，敏感路径继续脱敏。
- 资源页显示 API 请求、Token、磁盘、CPU、内存和任务数，并区分本轮、里程碑和历史累计值。
- 验收条件包括 80×24、120×36、窄屏、无颜色终端、中文宽字符、断线重连、暂停恢复和高频事件刷新。

### M3 · 交互与可访问性

- 支持 Tab、Shift+Tab、方向键、数字快捷键和 `?` 帮助页，所有主要功能不依赖鼠标。
- 增加状态颜色以外的文本标识，确保无颜色模式仍能区分成功、等待、失败和阻塞。
- 统一确认、取消、返回、停止和退出行为，避免输入被后台事件吞掉。
- 支持终端缩放后立即重新布局，长消息可展开和收起，保留可复制的纯文本模式。
- 验收条件包括键盘主流程、鼠标可选流程、中文输入、终端缩放、SIGINT 和终端恢复。

### M4 · 任务控制与恢复

- TUI 内支持新建里程碑、续跑、暂停、停止和查看待决策问题。
- 状态 20 时显示阻塞摘要、涉及文件和可执行的决策选项，允许用户输入反馈后继续。
- 续跑可以继承副本、权限、Agent 配置和剩余预算，同时记录配置变更。
- 验收条件包括暂停期间不启动新轮、停止后子进程回收、续跑不丢失目标、异常退出可恢复。

### M5 · 诊断、测试与发布

- 增加 TUI 状态模型和渲染快照测试，覆盖窄屏、宽字符、缺失指标和事件乱序。
- 增加 10 分钟事件压力测试，验证高频消息下无卡顿、内存增长受控和退出清理。
- 更新中文手册、无障碍键位表、故障码说明和公开演示截图。
- 通过完整 Python 单测、Bubblewrap 集成测试、真实宿主检查和发行包复建后发布 1.1.0 候选版。

### 建议实施顺序

1. M1 子 Agent 状态模型与预算边界。
2. M2 TUI 信息架构和状态渲染。
3. M3 键盘、窄屏和可访问性回归。
4. M4 状态 20 反馈、暂停和续跑交互。
5. M5 压力测试、文档和发布候选。

### 1.1.0 不包含

- Windows 或 macOS 原生隔离实现。
- ARM64 正式支持。
- 自动下载并信任未验证的更新签名公钥。
- 默认启用 `danger-full-access`。
- 将 Agent 修改自动写回原始项目。
