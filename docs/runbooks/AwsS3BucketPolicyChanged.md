# Runbook: AwsS3BucketPolicyChanged

- **Alert:** `AwsS3BucketPolicyChanged`
- **Severity:** warning
- **Components:** S3, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.8

## Summary

A bucket's policy, ACL, CORS, lifecycle or replication was written or deleted. Buckets change through OpenTofu; any other change may open a bucket to reading, copy its objects to another account, or expire them early.

## Symptoms

`AwsS3BucketPolicyChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible exposure or loss of the bucket's data: **SEV2** when unexplained, SEV1 if objects were read or copied out; **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change, with what it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="s3.amazonaws.com" | detail_recipientAccountId="<the account>" | detail_eventName="<the call>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters_bucketName` names the bucket.
2. **OpenTofu's view:** find the root module that owns the bucket, and plan it without applying, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out (steps 1 to 5):

    ```bash
    git -C ~/GitHub/russetleaf-infra grep -l '<bucket name without its random suffix>' -- envs/
    ```

    **Expected:** files under one `envs/<module>/` folder (`envs/security` for the trail's, Config's and the audit log's buckets; `envs/onprem` for russetleaf-onprem's). Its plan then shows `No changes.` if an apply made the change, or the change to undo if someone else did.
3. **Security Hub:** signed in to `russetleaf-security-tooling`, Security Hub's delegated administrator, with `read-only`, open the [Security Hub CSPM console](https://console.aws.amazon.com/securityhub/) in `us-east-1`, choose **Controls** in the navigation pane, and for each of `S3.1`, `S3.2`, `S3.3`, `S3.5` and `S3.8`, search for the control, choose it, and find the finding for the bucket. **Expected:** **Passed** for each (a new finding can take up to a day after the change; the screen's labels decide).

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker opening a bucket.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, a change from `russetleaf-infra`): plan and apply the root module check 2 found, which restores the bucket's policy, ACL, CORS, lifecycle and replication to the code, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out (its read-only checks of the clone and the folder first). For `envs/security`, in `~/GitHub/russetleaf-infra/envs/security` with the CLI signed in (for `envs/onprem`, its Bitwarden variables first, no `-var-file`, `onprem.tfplan`, `onprem-plan` and `AWS_PROFILE=rl-onprem-admin`):

    ```bash
    tofu init
    tofu plan -var-file=security.tfvars -out=security.tfplan
    tofu show -no-color security.tfplan > ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu show -json security.tfplan > /dev/shm/security-plan.json
    AWS_PROFILE=rl-security-admin python3 ../../tools/check_plan.py /dev/shm/security-plan.json; rm -f /dev/shm/security-plan.json
    ```

    **Expected:** `OpenTofu has been successfully initialized!`; a `Plan:` line that changes only the bucket's settings the call wrote (`aws_s3_bucket_policy`, `aws_s3_bucket_lifecycle_configuration` and the like) and destroys nothing; then `0 problem(s)`. A setting the code does not hold (a CORS or replication configuration added by hand) is not in the plan: remove it with the AWS CLI, `aws s3api delete-bucket-cors --profile <account admin profile> --bucket <bucket>` or `aws s3api delete-bucket-replication --profile <account admin profile> --bucket <bucket>` (each prints nothing). After the plan's text is reviewed (searched for secrets first), apply it:

    ```bash
    tofu apply security.tfplan
    rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu plan -no-color -var-file=security.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
    ```

    **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.`; check 3's controls then pass.
- **Unexplained:** restore the settings first (above), revoke the identity by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, check the bucket's reads in the organization trail's data events, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsIamPolicyChanged.md`](AwsIamPolicyChanged.md).
