# Runbook: AwsRootUserActivity

- **Alert:** `AwsRootUserActivity`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.1

## Summary

A root user signed in or made a call, other than AWS acting for it (`invokedBy`) or an AWS service event. The root users are used only for the few tasks that need them, recorded beforehand, so any other use is a possible account takeover. The management account's root sign-ins also reach `#rl-critical` through step 2.1b's EventBridge alert.

## Symptoms

`AwsRootUserActivity` in `#rl-security`, naming the account, the call and the source address.

## Impact

The root user can do anything in its account, including closing it: **SEV1** if the use is not the operator's, **SEV3** for a recorded task.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **Every root call in the last hour:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_userIdentity_type="Root" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** the calls of the recorded task only, from the operator's address. `detail_eventName` and `detail_sourceIPAddress` show what was done and from where.
2. **Ask the operator** whether a root task was planned for that account and time (the root sign-in check, an account closure, a support case that needs root).

## Likely causes

- A recorded root task.
- AWS's own sign-in check of a root user's MFA device.
- Stolen root credentials.

## Fixes

- **A recorded task:** none; note the alert in the task's record (risk none).
- **Unexplained** (risk high, the steps are reversible except a deletion the attacker made): reset the root password and remove the attacker's MFA devices from the account's root sign-in, delete any access key the root user has (**IAM**, **Security credentials**), and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, whenever the operator did not make the calls. CloudTrail's authoritative copy is in the organization trail's bucket in Log Archive.

## Related

[`AwsConsoleAuthenticationFailures.md`](AwsConsoleAuthenticationFailures.md); [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md); the security overview dashboard in Grafana's organization **Security**.
