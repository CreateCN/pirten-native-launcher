# Security notes for Pirten Native 1.0.0

## Intended use

Pirten Native launches the Codex CLI for a user-owned, filtered working copy on Ubuntu 26.04 amd64. Bubblewrap creates a separate mount, network, PID, IPC and UTS namespace. A host-side broker exposes only the API relay and policy-approved HTTPS requests over private Unix sockets. The sandbox does not receive the host proxy endpoint or the real API credential. The host launcher can use a hidden terminal prompt or a dedicated desktop keyring entry. Background jobs require the saved entry. Host code handling the credential and the API relay run in the same trust domain.

The default deny policy does not allow arbitrary host networking. The relay checks the requested hostname and TLS SNI against configured exact domains. Remote proxy DNS is selected by the network policy when configured. An upstream proxy that resolves a name remotely is part of the trust boundary. The local process cannot independently prove the final IP chosen by that proxy. Do not approve an upstream proxy you do not trust. Direct connections are not an implicit fallback when proxying fails.

## Permission modes

Interactive sessions use Codex workspace-write and automatic approval by default. `--manual-review` asks for human approval. Automatic milestone mode (`--loop`) uses full Codex permissions within the Bubblewrap sandbox unless `--workspace-write` is explicitly supplied. In both modes, the outer mount and network policy still apply. Full permissions can modify or delete files in the sandbox working copy, run available tools, and send data to allowed network services. They do not grant access to the original project, host credentials, arbitrary websites, or unmounted host files by default.

Native Codex subagents share the working copy and permissions. Optional independent reviewers run serially before the final review. A read-only review agent is enforced by its mount and tool policy and receives no website socket. It can still read the files mounted for review.

## Data and update handling

- Model integration tests use synthetic credentials and test projects. No production API request is part of the release test evidence.
- The launcher does not read SSH keys, browser credentials, cloud credentials, or unrelated application secrets for normal operation.
- Workspace filtering reduces accidental exposure but cannot detect every secret embedded in source files. Review a copy before allowing it to reach a model or an approved website.
- Local checkpoints and exported patches may contain private project content. They remain user-local and are not automatically uploaded. Review exports before sharing.
- Signed updates are opt-in and use an Ed25519 public key pinned by the user. A public key must be checked using a separate trusted channel before pinning. The project has no independently verified official release key at this time, so update trust and automatic updates must remain disabled.
- Installation and rollback store paired executable and configuration snapshots under the user's private data directory. Rollback refuses to overwrite a configuration changed since upgrade unless the user explicitly requests paired restoration.

## Threats outside the guarantee

This software does not protect against a compromised kernel, root user, Bubblewrap binary, system Python or other host dependency. It does not prevent an allowed remote website or API provider from retaining data. It cannot enforce model-provider billing limits beyond the configured local accounting and request guards. A sandbox process can consume the resources allowed by its user scope and configured quota. Notifications and desktop keyring behavior depend on the active GNOME session. A remote DNS proxy may select a private or unexpected destination even when the client validated the hostname, so the proxy operator remains trusted.

The release has not received an independent third-party security audit. Integration tests exercise the local Bubblewrap and systemd setup with synthetic services. They do not establish production API reliability, provider billing behavior, or security on other distributions and architectures.

## Reporting

Do not include API keys, real project files, private proxy credentials, or unredacted logs in a report. Provide a minimal synthetic reproduction, the Pirten Native version, Ubuntu and kernel version, and the relevant command output after reviewing it for sensitive values. No public security contact or disclosure SLA is defined by this local project yet.
