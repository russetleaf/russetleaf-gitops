# Runbook: WorkspaceAdminChange

- **Alert:** `WorkspaceAdminChange`
- **Severity:** warning
- **Components:** Google Workspace's admin roles and domain settings, the audit job (`workspace-audit`)
- **Related decisions:** [ADR 1059](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1059-google-workspace-identity/); [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.16 spec](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/)

## Summary

The account in the alert's `actor_email` label made the admin change in its `event_name` label: a role created, changed, assigned or removed (`DELEGATED_ADMIN_SETTINGS`), an administrator privilege granted or revoked, or a domain setting changed (`DOMAIN_SETTINGS`). Only the super administrator `<name>-admin@russetleaf.dev` makes such changes, so one the operator did not make means that account is misused.

## Symptoms

`WorkspaceAdminChange` in `#rl-security`; for a granted or revoked privilege, also the Alert Center's emails **User granted Admin privilege** or **User's Admin privilege revoked** (step 0.1).

## Impact

**SEV3** for a change the operator made; **SEV1** otherwise, since the super administrator controls every account, the domain's mail and the project's identity.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`): **Explore**, the organization **Security**, data source **Loki**.

1. **The change's details:**

    ```text
    {job="workspace-audit", application="admin"} | json | event_name="<event_name>"
    ```

    The `parameters_*` fields name the role, the user (`parameters_USER_EMAIL`) or the setting (`parameters_SETTING_NAME`) and the old and new values.
2. **The same in Google's log:** Admin console, **Menu → Reporting → Audit and investigation → Admin log events**.

## Likely causes

- A change the operator made (a new role, the reports mailbox's role, a Gmail setting).
- A misused super administrator session.

## Fixes

- **The operator's change:** none; record it in the alert's thread.
- **Not the operator** (a change outside Git): undo the change in the Admin console, then secure the super administrator as in [`WorkspaceSuspiciousSignIn.md`](WorkspaceSuspiciousSignIn.md) (sign out of all sessions, a new password, the security keys checked).

## Escalation

Not the operator: declare a security incident ([`incident-response.md`](incident-response.md)).

## Related

[`WorkspaceSecondFactorChange.md`](WorkspaceSecondFactorChange.md); [`WorkspaceSuspiciousSignIn.md`](WorkspaceSuspiciousSignIn.md).
