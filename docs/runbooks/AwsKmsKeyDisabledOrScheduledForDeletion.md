# Runbook: AwsKmsKeyDisabledOrScheduledForDeletion

- **Alert:** `AwsKmsKeyDisabledOrScheduledForDeletion`
- **Severity:** warning
- **Components:** KMS, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.7

## Summary

A customer managed KMS key was disabled or scheduled for deletion. Data encrypted under a deleted key cannot be read again, so outside a planned retirement through OpenTofu this is a possible destructive attack. A scheduled deletion waits at least 7 days and can be canceled until then.

## Symptoms

`AwsKmsKeyDisabledOrScheduledForDeletion` in `#rl-security`, naming the identity, the call and the account.

## Impact

What the key protects stops working: the OpenTofu state, the backups, the alert topics. **SEV1** for an unexplained change to a key in use, **SEV3** for a planned retirement.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change and the key:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="kms.amazonaws.com" | detail_eventName=~"DisableKey|ScheduleKeyDeletion"
    ```

    **Expected:** an apply recorded at that time that removes the key from the code; `detail_requestParameters_keyId` names the key.
2. **The key's state:** in the account, **Key Management Service**, **Customer managed keys**, the key. **Expected:** the state the apply intended.

## Likely causes

- A key retired through OpenTofu.
- A hand change during debugging.
- An attacker destroying access to data.

## Fixes

- **A retirement:** none (risk none).
- **Not planned** (risk low, reversible within the waiting period): cancel the deletion (**Key actions**, **Cancel key deletion**) and enable the key (**Key actions**, **Enable**), then apply the root module that owns it to confirm no change remains.
- **Unexplained:** cancel and enable first, revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, when no planned retirement explains the change.

## Related

[`AwsCloudTrailChanged.md`](AwsCloudTrailChanged.md); the [cryptography inventory](https://docs.russetleaf.dev/security/cryptography/).
