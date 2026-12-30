# Changelog

## 1.2.0 — 2026-12-30

- 增加 `--auto`、`-w`、`-c`、`-r`、`-u`、`-W` 和 `-s` 短别名。
- 支持把工作区路径直接放在命令末尾，减少日常启动输入。
- `--infinite` 作为 `--unlimited-rounds` 的易记别名。

## 1.1.4 — 2026-12-30

- `--max-requests` 支持 `unlimited`，可取消累计请求数停止条件。
- 仍保留每轮请求限制、Token、费用、磁盘、无进展和人工停止保护。

## 1.1.3 — 2026-12-30

- 固定轮次未显式指定累计请求上限时，按轮数乘以每轮请求上限自动计算。
- 新增 `--unlimited-rounds`，取消轮次数量限制，同时保留累计请求、用量、磁盘和无进展保护。
- 后台模式、续跑会话、内层 Codex 提示和 TUI 均支持无限轮次。

## 1.1.2 — 2026-12-30

- 修复续跑记录拒绝同时保存开发子 Agent 和独立复核 Agent 的问题。
- 保持两类 Agent 共用当前工作副本、权限和预算的既有策略。

## 1.1.1 — 2026-12-30

- 启动前 TLS 探测对超时、EOF 和连接重置沿原路径最多重试两次。
- 证书验证失败立即停止，错误输出不包含证书和代理异常详情。
- 保留白名单、代理端解析和禁止隐式直连策略。重试无法修复持续不可用的代理出口。

## 1.1.0 — 2026-12-29

协作开发和 TUI 可用性更新。

- 开发子 Agent 与独立只读复核 Agent 可以同时配置，二者继续使用不同的隔离和写入边界。
- TUI 增加 Agent 角色、状态、最近动作、帮助页、决策页、搜索、角色筛选、Tab 导航和窄屏布局。
- 状态 20 自动展示脱敏的 `HANDOFF.md` 摘要，`S` 支持安全停止并恢复终端。
- 增加 TUI 状态模型回归测试和伪终端集成覆盖。

## 1.0.0 — 2026-12-29

First consolidated release of the local Ubuntu implementation. It includes the work accumulated through the v0.5–v0.9 milestones.

- Added per-user installation, integrity verification, paired executable and configuration rollback, and conservative uninstall behavior.
- Added reproducible zipapp construction and opt-in offline Ed25519 update verification. No official public key is bundled or trusted by default.
- Added private workspace copies, filters for credentials and unsafe filesystem entries, host checkpoints, quota-backed work volumes, patch review and export.
- Added versioned network settings, exact HTTPS allowlists, host API relay, proxy routing, bounded retries, request accounting and fail-closed behavior.
- Added isolated read-only review agents, Codex TUI status and message display, background user services, pause/resume/stop, desktop notifications and stalled-progress detection.
- Added Ubuntu Rust tool installation with fixed package hashes and runtime integrity verification.

See the [verification record](docs/RELEASE-VERIFICATION.zh-CN.md) for test scope. This release does not claim an independent security audit or a live production API test.
