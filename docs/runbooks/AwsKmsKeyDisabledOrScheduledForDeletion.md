# Runbook: AwsKmsKeyDisabledOrScheduledForDeletion

- **Alert:** `AwsKmsKeyDisabledOrScheduledForDeletion`
- **Severity:** warning
- **Components:** KMS, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.7

## Summary

A customer managed KMS key was disabled or scheduled for deletion. Data encrypted under a deleted key cannot be read again, so outside a planned retirement through OpenTofu this is a possible destructive attack. A scheduled deletion waits at least 7 days and can be canceled until then.

## Symptoms

`AwsKmsKeyDisabledOrScheduledForDeletion` in `#rl-security`, naming the identity, the call and the account.

## Impact

What the key protects stops working: the OpenTofu state, the backups, the alert topics. **SEV1** for an unexplained change to a key in use, **SEV3** for a planned retirement.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change and the key:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="kms.amazonaws.com" | detail_eventName=~"DisableKey|ScheduleKeyDeletion"
    ```

    **Expected:** an apply recorded at that time that removes the key from the code; `detail_requestParameters_keyId` names the key.
2. **The key's state:** signed in to the alert's account (`account_id`) with `read-only`, open the [AWS KMS console](https://console.aws.amazon.com/kms), choose the alert's Region with the Region selector in the upper-right corner, choose **Customer managed keys** in the navigation pane, and find the key by the ID in `detail_requestParameters_keyId`. **Expected:** the state the apply intended; an unplanned change shows **Pending deletion** or **Disabled**. With the AWS CLI instead, after `aws sso login --sso-session russetleaf`, with the account's `read-only` profile (`rl-security-readonly` shown; `rl-<account code>-readonly` otherwise) and the alert's Region:

    ```bash
    aws kms describe-key --profile rl-security-readonly --region us-east-1 --key-id <key ID> \
      --query 'KeyMetadata.[KeyState,DeletionDate]' --output text
    ```

    **Expected:** `Enabled` and `None` for a key in use; `PendingDeletion` with a date, or `Disabled`, for the change the alert reports.

## Likely causes

- A key retired through OpenTofu.
- A hand change during debugging.
- An attacker destroying access to data.

## Fixes

- **A retirement:** none (risk none).
- **Not planned** (risk low, reversible within the waiting period, a command), in this order:
    1. **Cancel the deletion and enable the key,** signed in to the alert's account with the `admin` permission set (the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then the account's `admin` console link). In the [AWS KMS console](https://console.aws.amazon.com/kms), in the alert's Region, choose **Customer managed keys**, choose the check box for the key, then **Key actions** and the cancel action (AWS's page for it did not load when this runbook was checked; the console names it **Cancel key deletion**, and the screen decides), then, with the check box still chosen, **Key actions**, **Enable** ([Enable and disable keys](https://docs.aws.amazon.com/kms/latest/developerguide/enabling-keys.html)). A canceled key is left **Disabled** ("When this operation succeeds, the key state of the KMS key is `Disabled`"), so the enable is needed after a cancel too. With the AWS CLI instead (the account's `admin` profile, `rl-security-admin` shown, and the alert's Region):

        ```bash
        aws kms cancel-key-deletion --profile rl-security-admin --region us-east-1 --key-id <key ID> \
          --query KeyId --output text
        aws kms enable-key --profile rl-security-admin --region us-east-1 --key-id <key ID>
        aws kms describe-key --profile rl-security-readonly --region us-east-1 --key-id <key ID> \
          --query 'KeyMetadata.KeyState' --output text
        ```

        **Expected:** the key's ARN from the cancel (a key only disabled answers `KMSInvalidStateException` there, which is expected: go on), nothing from the enable, then `Enabled`.
    2. **Confirm no change remains:** plan the root module that owns the key (`envs/security` for the trail's, Config's and the alerts' keys; `envs/onprem` for russetleaf-onprem's), as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out (its read-only checks of the clone and the folder first). For `envs/security`, in `~/GitHub/russetleaf-infra/envs/security` with the CLI signed in:

        ```bash
        tofu init
        tofu plan -var-file=security.tfvars -out=security.tfplan
        tofu show -no-color security.tfplan > ~/.local/state/russetleaf/handoff/security-plan.txt
        tofu show -json security.tfplan > /dev/shm/security-plan.json
        AWS_PROFILE=rl-security-admin python3 ../../tools/check_plan.py /dev/shm/security-plan.json; rm -f /dev/shm/security-plan.json
        ```

        **Expected:** `No changes.` and `0 problem(s)`: then delete the saved plan and its text (`rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt`). If the plan changes the key (its `is_enabled`, for example), review the text (searched for secrets first), then `tofu apply security.tfplan`, `rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt` and a second plan, `tofu plan -no-color -var-file=security.tfvars 2>&1 | grep -E '^(No changes|Plan:)'`. **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.`
- **Unexplained:** cancel and enable first (step 1 above), revoke the identity by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, when no planned retirement explains the change.

## Related

[`AwsCloudTrailChanged.md`](AwsCloudTrailChanged.md); the [cryptography inventory](https://docs.russetleaf.dev/security/cryptography/).
