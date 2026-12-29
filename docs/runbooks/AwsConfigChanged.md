# Runbook: AwsConfigChanged

- **Alert:** `AwsConfigChanged`
- **Severity:** warning
- **Components:** AWS Config, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.9

## Summary

AWS Config's configuration recorder was stopped or changed, or its delivery channel was changed or deleted. Config records every resource's history and feeds the Security Hub checks; a stopped recorder hides the changes that follow.

## Symptoms

`AwsConfigChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

While the recorder is stopped, the account's resource history and its Security Hub checks go stale: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="config.amazonaws.com" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time, or AWS Config's own service-linked set-up.
2. **The recorder is recording:** in the account, **AWS Config**, **Settings**. **Expected:** **Recording is on**.

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker hiding later changes.

## Fixes

- **An apply:** none (risk none).
- **Stopped or changed by hand** (risk low, reversible, a change in `russetleaf-infra`): apply the root module that owns the recorder again, which starts it and restores its delivery channel.
- **Unexplained:** restore the recorder first, revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsCloudTrailChanged.md`](AwsCloudTrailChanged.md).
