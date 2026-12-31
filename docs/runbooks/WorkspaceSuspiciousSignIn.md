# Runbook: WorkspaceSuspiciousSignIn

- **Alert:** `WorkspaceSuspiciousSignIn`
- **Severity:** warning
- **Components:** Google Workspace (the account in the alert), the audit job (`workspace-audit`)
- **Related decisions:** [ADR 1059](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1059-google-workspace-identity/); [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.16 spec](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/)

## Summary

Google recorded the login event `suspicious_login` ("Google has detected a suspicious login") for the account in the alert's `actor_email` label. Security keys are enforced for every account, so a password alone does not sign in, but the attempt means someone else may know the password. Google's Alert Center also emails a **Suspicious login** alert to the daily account (step 0.1).

## Symptoms

`WorkspaceSuspiciousSignIn` in `#rl-security`, and the Alert Center's email.

## Impact

**SEV2** until the sign-in is explained: a known password is one factor away from the account, and the super administrator controls the whole organization.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`): **Explore**, the organization **Security**, data source **Loki**.

1. **The account's recent sign-ins,** replacing `<account>`:

    ```text
    {job="workspace-audit", application="login"} | json | actor_email="<account>"
    ```

    Compare `ip_address`, `region_code` and `parameters_login_challenge_method` with where the operator was; `login_success` after the suspicious event means the second factor was passed.
2. **Google's view:** in the Admin console, signed in as the super administrator, **Menu → Security → Alert center**, the **Suspicious login** alert's details.

## Likely causes

- The operator signing in from a new device or network.
- A password guessed or leaked, stopped at the security key.

## Fixes

- **Not the operator** (risk low, a change outside Git): change the account's password at once (an [account password](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#generated-passwords-and-passphrases), 24 characters: `A-Z`, `a-z`, `0-9` and `!@#$%^&*`, in its Bitwarden item, which is then checked), and check its security keys and recovery details. For the reports mailbox, a password change also ends its refresh token, so a new consent follows ([the DMARC reports OAuth client setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/dmarc-reports-oauth-client/)).
- **The operator:** none; note it in the alert's thread.

## Escalation

A `login_success` not made by the operator: declare a security incident ([`incident-response.md`](incident-response.md)) and follow `credential-leak.md` in `russetleaf-docs` ([the runbook index](https://docs.russetleaf.dev/runbooks/)).

## Related

[`WorkspaceNewCountry.md`](WorkspaceNewCountry.md); [`WorkspaceSecondFactorChange.md`](WorkspaceSecondFactorChange.md); `platform/workspace-audit/README.md`.
