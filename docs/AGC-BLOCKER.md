# AGC 检查点阻塞记录

日期：2026-12-29

## 现象

v1.1 代码和测试已经通过验证，但 `agc checkpoint` 拒绝提交，提示：

```text
agc: unit edits files that already had uncommitted changes
cannot separate your work from pre-existing edits in:
docs/TUI-ROADMAP.zh-CN.md, docs/USER-GUIDE.zh-CN.md
```

## 调查

- Git 工作树中的文档差异在本轮开始前已经存在，AGC 将它们记录为 `baseline_dirty`。
- 当前 v1.1 改动确实需要更新这两份文档，因此默认的 `require_clean_baseline=true` 无法区分旧差异和本轮差异。
- Python 编译、发行检查、54 项单元测试和伪终端集成都通过，阻塞不是验证失败。
- 未使用 `git reset`、`git clean`、手工提交或历史改写。

## 处理

用户明确要求提交全部 v1.1 改动后，临时使用 AGC 已提供的 `require_clean_baseline=false` 配置选项。提交前审阅全部待提交路径，提交完成后恢复全局配置中的 `require_clean_baseline=true`。

该临时选项只允许本次已验证的 v1.1 文件进入检查点，不改变项目代码、隔离策略或远程仓库状态。
