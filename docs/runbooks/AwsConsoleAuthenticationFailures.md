# Runbook: AwsConsoleAuthenticationFailures

- **Alert:** `AwsConsoleAuthenticationFailures`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.6

## Summary

A console sign-in failed with `Failed authentication`: a wrong password for a root user or an IAM user. One failure is usually a mistyped password; several, or failures from an address the project does not use, are password guessing.

## Symptoms

`AwsConsoleAuthenticationFailures` in `#rl-security`, naming the identity, the account and the source address.

## Impact

None while the password and the MFA device hold: **SEV3** for a mistyped password, **SEV2** for guessing.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The failures and successes for the account in the last day:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventName="ConsoleLogin" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** a failure followed by the operator's successful sign-in from the same address (`detail_sourceIPAddress`). Repeated failures, or failures from other addresses, are guessing; a success from such an address is a compromise.
2. **Ask the operator** whether they signed in to that account at that time.

## Likely causes

- A mistyped password.
- Password guessing against a root email address found in public.

## Fixes

- **A mistyped password:** none (risk none).
- **Guessing** (risk low, reversible): confirm the identity's MFA devices are the security keys only, rotate the password if it may be known (a Bitwarden item update, checked as the account sign-in guide's check of a new Bitwarden item sets out), and watch for [`AwsRootUserActivity`](AwsRootUserActivity.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when the failures are not the operator's; SEV1 if a success from the same address follows.

## Related

[`AwsRootUserActivity.md`](AwsRootUserActivity.md); [`AwsConsoleSignInWithoutMfa.md`](AwsConsoleSignInWithoutMfa.md).
