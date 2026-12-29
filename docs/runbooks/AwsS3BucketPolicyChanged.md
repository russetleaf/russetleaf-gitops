# Runbook: AwsS3BucketPolicyChanged

- **Alert:** `AwsS3BucketPolicyChanged`
- **Severity:** warning
- **Components:** S3, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.8

## Summary

A bucket's policy, ACL, CORS, lifecycle or replication was written or deleted. Buckets change through OpenTofu; any other change may open a bucket to reading, copy its objects to another account, or expire them early.

## Symptoms

`AwsS3BucketPolicyChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible exposure or loss of the bucket's data: **SEV2** when unexplained, SEV1 if objects were read or copied out; **SEV3** for an apply.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change, with what it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="s3.amazonaws.com" | detail_recipientAccountId="<the account>" | detail_eventName="<the call>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters_bucketName` names the bucket.
2. **OpenTofu's view:** the next plan of the root module that owns the bucket shows no change if the apply made it.
3. **Security Hub:** the S3 controls (S3.1, S3.2, S3.3, S3.5, S3.8) for that bucket. **Expected:** **Passed**.

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker opening a bucket.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, a change in `russetleaf-infra`): apply the root module again to restore the bucket's settings.
- **Unexplained:** restore the settings first, revoke the identity, check the bucket's reads in the organization trail's data events, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsIamPolicyChanged.md`](AwsIamPolicyChanged.md).
