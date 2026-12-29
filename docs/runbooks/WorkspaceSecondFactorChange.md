# Runbook: WorkspaceSecondFactorChange

- **Alert:** `WorkspaceSecondFactorChange`
- **Severity:** warning
- **Components:** Google Workspace's 2-Step Verification and security keys, the audit job (`workspace-audit`)
- **Related decisions:** [ADR 1059](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1059-google-workspace-identity/); [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.16 spec](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/)

## Summary

An account's second factor changed: in the login log, 2-Step Verification turned off (`2sv_disable`), a passkey or security key removed (`passkey_removed`) or the account left Advanced Protection (`titanium_unenroll`); in the admin log, an administrator registered or revoked a security key or passkey for a user (`SECURITY_KEY_REGISTERED_FOR_USER`, `REVOKE_SECURITY_KEY`, `PASSKEY_REVOKED`). An attacker who holds a password weakens the sign-in this way, or adds a key of their own.

## Symptoms

`WorkspaceSecondFactorChange` in `#rl-security`, with the event in its `event_name` label and the acting account in `actor_email`.

## Impact

**SEV3** for the operator's own change (a lost or replaced YubiKey); **SEV1** otherwise.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`): **Explore**, the organization **Security**, data source **Loki**.

1. **The events:**

    ```text
    {job="workspace-audit"} | json | event_name=~"2sv_disable|passkey_removed|titanium_unenroll|SECURITY_KEY_REGISTERED_FOR_USER|REVOKE_SECURITY_KEY|PASSKEY_REVOKED"
    ```

    For an admin event, `parameters_USER_EMAIL` is the account changed.
2. **The account's keys:** Admin console, **Menu → Directory → Users** → the account → **Security**: the security keys listed are `yubikey-primary` and `yubikey-backup` only, and **Advanced Protection** shows **On**.

## Likely causes

- The operator replacing a lost or worn YubiKey.
- An attacker removing a factor or adding a key of their own.

## Fixes

- **The operator's change:** none; record it in the alert's thread.
- **Not the operator** (a change outside Git): remove any key that is not `yubikey-primary` or `yubikey-backup`, enroll the account in Advanced Protection again, and secure it as in [`WorkspaceSuspiciousSignIn.md`](WorkspaceSuspiciousSignIn.md).

## Escalation

Not the operator: declare a security incident ([`incident-response.md`](incident-response.md)).

## Related

[`WorkspaceAdminChange.md`](WorkspaceAdminChange.md); [`WorkspaceSuspiciousSignIn.md`](WorkspaceSuspiciousSignIn.md).
