# Runbook: AwsUnauthorizedApiCalls

- **Alert:** `AwsUnauthorizedApiCalls`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.2

## Summary

AWS refused a call with an `UnauthorizedOperation` or `AccessDenied` error. One refusal is usually a missing permission; many, across services, for one identity, are the pattern of stolen credentials being tried out (cloud discovery).

## Symptoms

`AwsUnauthorizedApiCalls` in `#rl-security`, naming the identity, the call, the error and the account. The alert fires again every 5 minutes while refusals continue.

## Impact

None by itself, since the call was refused: **SEV3** for a missing permission, **SEV2** when the identity's credentials may be stolen.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The identity's refusals in the last hour:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_userIdentity_arn="<the identity>" | detail_errorCode=~"(.*UnauthorizedOperation|AccessDenied.*)"
    ```

    **Expected:** one call, or a few, matching a task under way (a new OpenTofu module, a new controller in the cluster, a console page the permission set cannot read). Many different calls across services, or calls from an address the project does not use (`detail_sourceIPAddress`), point to stolen credentials.
2. **The identity's successful calls in the same hour:** the same query with `| detail_errorCode=""`. **Expected:** the identity's usual work.

## Likely causes

- A role or the cluster's IAM user missing a permission a new task needs.
- The console reading a page the permission set may not read.
- Stolen credentials being tried out.

## Fixes

- **A missing permission** (risk low, reversible, a change in `russetleaf-infra`): grant the permission the task needs, as `AGENTS.md` sets out ("A credential is created with the permissions of every step that uses it"), or stop the task that needs it.
- **Possibly stolen credentials** (risk medium, reversible): deactivate the access key (**IAM**, **Users**, the user, **Security credentials**, **Actions**, **Deactivate**) or revoke the role's sessions (**IAM**, **Roles**, the role, **Revoke sessions**), then follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when the refusals are not explained by a task under way.

## Related

[`AwsRootUserActivity.md`](AwsRootUserActivity.md); GuardDuty's findings in `#rl-security`.
