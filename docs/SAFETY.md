# DeskPilot-AI Safety Model

DeskPilot-AI treats desktop automation as a high-trust capability that must fail closed.

## Defense-in-Depth Controls

1. **Blocked-pattern filter**: Commands matching configured destructive patterns (e.g. `rm -rf /`, `sudo `, `mkfs`, `dd if=`) are rejected immediately and logged with `outcome="blocked"` and `risk_level="critical"`.
2. **Path jail**: File operations resolve candidate paths against `path_jail_root` and reject any traversal outside the workspace root.
3. **Command allowlist**: Only explicitly allowlisted binaries may be invoked by automated tools.
4. **Risk-based approval gates**: Actions classified as `high` or `critical` risk enter `waiting_approval` and require an explicit human decision (`approved` or `denied`) before proceeding.
5. **Dry-run mode**: Users can pass `dry_run: true` per command or set `dry_run_default: true` globally to preview plans without side effects.
6. **Rate limiting & security headers**: Per-client token-bucket throttling and defensive headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`) protect the API surface.
7. **Audit trail**: Every command, blocked attempt, workflow mutation, task cancellation, approval decision, and policy change writes a structured record to the audit log.

## Operational Recommendations

- Run the API container as a non-root user with dropped Linux capabilities.
- Keep `DESKPILOT_WORKSPACE_ROOT` scoped to a dedicated directory.
- Review pending approvals and critical audit entries regularly.
