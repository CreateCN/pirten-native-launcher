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
