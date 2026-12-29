# Runbook: AwsBreakGlassSession

- **Alert:** `AwsBreakGlassSession`
- **Severity:** warning
- **Components:** IAM Identity Center, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; the step 2.1b spec, decision 8

## Summary

A session of the break-glass permission set's role started (`AssumeRoleWithSAML` for a role named `AWSReservedSSO_break-glass_<id>`), in the console or the CLI. Step 2.1b's EventBridge alert covers the break-glass console sign-ins; this alert covers every session, the CLI ones included.

## Symptoms

`AwsBreakGlassSession` in `#rl-security`, naming the user, the account and the source address.

## Impact

Full administrator access to the account: **SEV1** unless the operator started it for a recorded test or an incident.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **What the session did:** the session's calls carry the role's name in their identity.

    ```logql
    {job="aws-cloudtrail"} | json | detail_userIdentity_arn=~".*AWSReservedSSO_break-glass_.*"
    ```

    **Expected:** the calls of the recorded test or incident, from the operator's address.
2. **Ask the operator** whether a break-glass test or an incident is under way.

## Likely causes

- The break-glass test, recorded beforehand.
- An incident in which IAM Identity Center's normal access failed.
- A stolen break-glass credential.

## Fixes

- **A test or an incident:** none; note the alert in its record (risk none).
- **Unexplained** (risk medium, reversible): remove the break-glass user's assignment to the permission set in IAM Identity Center, revoke the role's sessions (**IAM**, **Roles**, the role, **Revoke sessions**), and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, when the operator did not start the session.

## Related

[`AwsRootUserActivity.md`](AwsRootUserActivity.md); [`AwsIamPolicyChanged.md`](AwsIamPolicyChanged.md).
