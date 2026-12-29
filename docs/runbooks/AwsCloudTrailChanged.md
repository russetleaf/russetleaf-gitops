# Runbook: AwsCloudTrailChanged

- **Alert:** `AwsCloudTrailChanged`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.5

## Summary

A trail was created, updated, deleted, started or stopped. The organization trail changes only through OpenTofu (`envs/org` in `russetleaf-infra`), and the service control policy `scp-protect-security-services` refuses these calls in member accounts to every role but the `admin` and `break-glass` permission sets', so a change by any other identity is a possible attempt to stop the record of what follows.

## Symptoms

`AwsCloudTrailChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

While a trail is stopped, the organization's calls go unrecorded and these alerts go quiet: **SEV1** for an unexplained `StopLogging` or `DeleteTrail`, **SEV3** for an apply.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="cloudtrail.amazonaws.com" | detail_eventName=~"CreateTrail|UpdateTrail|DeleteTrail|StartLogging|StopLogging"
    ```

    **Expected:** an apply of `envs/org` recorded at that time; `detail_requestParameters_name` names the trail.
2. **The trail is logging:** in the management account, **CloudTrail**, **Trails**, the organization trail. **Expected:** **Status** `Logging`.

## Likely causes

- An apply of `envs/org`.
- A hand change during debugging.
- An attacker hiding activity.

## Fixes

- **An apply:** none (risk none).
- **The trail stopped or changed by hand** (risk low, reversible, a change in `russetleaf-infra`): apply `envs/org` again, which starts the trail and restores its settings.
- **Unexplained:** restore the trail first, then revoke the identity, and follow [`incident-response.md`](incident-response.md); the gap's calls are missing from the record, so GuardDuty's findings and the Config history cover that window.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, for any `StopLogging` or `DeleteTrail` not made by an apply.

## Related

[`AwsConfigChanged.md`](AwsConfigChanged.md); [`AwsKmsKeyDisabledOrScheduledForDeletion.md`](AwsKmsKeyDisabledOrScheduledForDeletion.md).
