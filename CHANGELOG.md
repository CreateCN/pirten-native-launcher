# Changelog

## 1.0.0 — 2026-12-29

First consolidated release of the local Ubuntu implementation. It includes the work accumulated through the v0.5–v0.9 milestones.

- Added per-user installation, integrity verification, paired executable and configuration rollback, and conservative uninstall behavior.
- Added reproducible zipapp construction and opt-in offline Ed25519 update verification. No official public key is bundled or trusted by default.
- Added private workspace copies, filters for credentials and unsafe filesystem entries, host checkpoints, quota-backed work volumes, patch review and export.
- Added versioned network settings, exact HTTPS allowlists, host API relay, proxy routing, bounded retries, request accounting and fail-closed behavior.
- Added isolated read-only review agents, Codex TUI status and message display, background user services, pause/resume/stop, desktop notifications and stalled-progress detection.
- Added Ubuntu Rust tool installation with fixed package hashes and runtime integrity verification.

See the [verification record](docs/RELEASE-VERIFICATION.zh-CN.md) for test scope. This release does not claim an independent security audit or a live production API test.
