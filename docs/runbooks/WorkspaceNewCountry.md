# Runbook: WorkspaceNewCountry

- **Alert:** `WorkspaceNewCountry`
- **Severity:** warning
- **Components:** Google Workspace, the audit job (`workspace-audit`)
- **Related decisions:** [ADR 1059](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1059-google-workspace-identity/); [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.16 spec](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/)

## Summary

A successful sign-in to a russetleaf.dev account in the last hour came from the country in the alert's `region_code` label (the Reports API's ISO 3166-1 code), and none in the 90 days before did (the tenant `security` keeps 90 days, its override in Loki's values). The sign-in passed a security key, so either the operator is traveling or using a VPN, or someone holds both the password and a key.

## Symptoms

`WorkspaceNewCountry` in `#rl-security`; it resolves after an hour on its own.

## Impact

**SEV3** when the operator explains it; **SEV1** otherwise, since a sign-in that passed a security key from elsewhere means a key or a session was taken.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`): **Explore**, the organization **Security**, data source **Loki**.

1. **The sign-ins from that country,** replacing `<code>`:

    ```text
    {job="workspace-audit", application="login"} | json | region_code="<code>"
    ```

    Note `actor_email`, `ip_address` and the time; `whois <ip_address>` on the workstation names the network (a VPN provider, a hotel, a mobile carrier).

## Likely causes

- The operator traveling, or on a VPN or mobile network that exits in another country.
- A stolen session or security key.

## Fixes

- **The operator:** none; note it in the alert's thread.
- **Not the operator** (a change outside Git): in the Admin console, signed in as the super administrator, **Menu → Directory → Users** → the account → **Sign out** of all sessions, change its password, remove and re-register its security keys, then follow [`WorkspaceSuspiciousSignIn.md`](WorkspaceSuspiciousSignIn.md)'s escalation.

## Escalation

Not the operator: declare a security incident ([`incident-response.md`](incident-response.md)).

## Related

[`WorkspaceSuspiciousSignIn.md`](WorkspaceSuspiciousSignIn.md); [`WorkspaceSecondFactorChange.md`](WorkspaceSecondFactorChange.md).
