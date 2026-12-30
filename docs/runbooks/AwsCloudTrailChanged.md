# Runbook: AwsCloudTrailChanged

- **Alert:** `AwsCloudTrailChanged`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.5

## Summary

A trail was created, updated, deleted, started or stopped. The organization trail, `rl-org-trail`, kept in Security Tooling, CloudTrail's delegated administrator, changes only through OpenTofu (`envs/security` in `russetleaf-infra`), and the service control policy `ProtectSecurityServices` (`envs/org`, `scp-protect-security-services.json`) refuses these calls in member accounts to every role but the `admin` and `break-glass` permission sets', so a change by any other identity is a possible attempt to stop the record of what follows.

## Symptoms

`AwsCloudTrailChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

While a trail is stopped, the organization's calls go unrecorded and these alerts go quiet: **SEV1** for an unexplained `StopLogging` or `DeleteTrail`, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="cloudtrail.amazonaws.com" | detail_eventName=~"CreateTrail|UpdateTrail|DeleteTrail|StartLogging|StopLogging"
    ```

    **Expected:** an apply of `envs/security` recorded at that time; `detail_requestParameters_name` names the trail.
2. **The trail is logging:** signed in to `russetleaf-security-tooling` with `read-only`, open the [CloudTrail console's **Trails** page](https://console.aws.amazon.com/cloudtrail/home?region=us-east-1#/trails) (the CloudTrail console, then **Trails** in the navigation pane) and choose `rl-org-trail`. **Expected:** the trail's page shows logging on (**Status** `Logging`), and offers **Stop logging**, not **Start logging**, at the top. With the AWS CLI instead, after `aws sso login --sso-session russetleaf` ([`aws-procedures.md`](aws-procedures.md#sign-in-with-the-aws-cli)):

    ```bash
    aws cloudtrail get-trail-status --profile rl-security-readonly --region us-east-1 \
      --name rl-org-trail --query IsLogging --output text
    ```

    **Expected:** `True`.

## Likely causes

- An apply of `envs/security`.
- A hand change during debugging.
- An attacker hiding activity.

## Fixes

- **An apply:** none (risk none).
- **The trail stopped** (risk low, reversible, a command): start it at once, before the apply below, so the record resumes. Sign in to `russetleaf-security-tooling` with the `admin` permission set (the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then the account's `admin` console link), open the [CloudTrail console's **Trails** page](https://console.aws.amazon.com/cloudtrail/home?region=us-east-1#/trails), choose `rl-org-trail`, and choose **Start logging** at the top of the trail's page ([Turning off logging for a trail](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/cloudtrail-turning-off-logging.html): "To resume logging for that trail, choose **Start logging** on the trail configuration page"). **Expected:** the trail's page shows logging on, and check 2's command prints `True`. With the AWS CLI instead:

    ```bash
    aws cloudtrail start-logging --profile rl-security-admin --region us-east-1 --name rl-org-trail
    aws cloudtrail get-trail-status --profile rl-security-readonly --region us-east-1 \
      --name rl-org-trail --query IsLogging --output text
    ```

    **Expected:** nothing from the first command, then `True`.
- **The trail changed or deleted by hand** (risk low, reversible, a change from `russetleaf-infra`): plan and apply `envs/security`, which restores the trail's settings, or creates it again, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out (its read-only checks of the clone and the folder first). Its commands, in `~/GitHub/russetleaf-infra/envs/security` with the CLI signed in:

    ```bash
    tofu init
    tofu plan -var-file=security.tfvars -out=security.tfplan
    tofu show -no-color security.tfplan > ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu show -json security.tfplan > /dev/shm/security-plan.json
    AWS_PROFILE=rl-security-admin python3 ../../tools/check_plan.py /dev/shm/security-plan.json; rm -f /dev/shm/security-plan.json
    ```

    **Expected:** `OpenTofu has been successfully initialized!`; a `Plan:` line that changes only `aws_cloudtrail.org` (or adds it, after a deletion) and destroys nothing; then `0 problem(s)`. After the plan's text is reviewed (searched for secrets first), apply it:

    ```bash
    tofu apply security.tfplan
    rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu plan -no-color -var-file=security.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
    ```

    **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.`; check 2 then shows the trail logging.
- **Unexplained:** restore the trail first (the two fixes above), then revoke the identity by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, and follow [`incident-response.md`](incident-response.md); the gap's calls are missing from the record, so GuardDuty's findings and the Config history cover that window.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, for any `StopLogging` or `DeleteTrail` not made by an apply.

## Related

[`AwsConfigChanged.md`](AwsConfigChanged.md); [`AwsKmsKeyDisabledOrScheduledForDeletion.md`](AwsKmsKeyDisabledOrScheduledForDeletion.md).
