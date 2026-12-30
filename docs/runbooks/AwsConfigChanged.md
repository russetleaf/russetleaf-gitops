# Runbook: AwsConfigChanged

- **Alert:** `AwsConfigChanged`
- **Severity:** warning
- **Components:** AWS Config, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.9

## Summary

AWS Config's configuration recorder was stopped or changed, or its delivery channel was changed or deleted. Config records every resource's history and feeds the Security Hub checks; a stopped recorder hides the changes that follow.

## Symptoms

`AwsConfigChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

While the recorder is stopped, the account's resource history and its Security Hub checks go stale: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="config.amazonaws.com" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time, or AWS Config's own service-linked set-up.
2. **The recorder is recording:** signed in to the alert's account (`account_id`) with `read-only`, in the alert's Region (`aws_region`), open the [AWS Config console](https://console.aws.amazon.com/config/home) and choose **Settings** in the navigation pane. **Expected:** on the **Customer managed recorder** tab, the recorder `default` recording (the tab offers no **Start recording**). With the AWS CLI instead, after `aws sso login --sso-session russetleaf` ([`aws-procedures.md`](aws-procedures.md#sign-in-with-the-aws-cli)), with the account's profile (`rl-<account code>-readonly`: `mgmt`, `security`, `logs`, `shared`, `onprem`, `backup` or `policytest`) and the alert's Region:

    ```bash
    aws configservice describe-configuration-recorder-status --profile rl-security-readonly \
      --region us-east-1 --query 'ConfigurationRecordersStatus[].[name,recording,lastStatus]' --output text
    ```

    **Expected:** one line with `default`, `True` and `SUCCESS` (a service-linked recorder, such as Security Hub's, may be listed too; it is always recording).

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker hiding later changes.

## Fixes

- **An apply:** none (risk none).
- **Stopped** (risk low, reversible, a command): start it at once, before the apply below. Sign in to the alert's account with the `admin` permission set (the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then the account's `admin` console link), in the alert's Region; open the [AWS Config console](https://console.aws.amazon.com/config/home), choose **Settings** in the navigation pane, and on the **Customer managed recorder** tab choose **Start recording**, then **Confirm** when prompted ([Starting the customer managed configuration recorder](https://docs.aws.amazon.com/config/latest/developerguide/managing-recorder_console-start.html)). **Expected:** check 2 shows the recorder recording. With the AWS CLI instead (the account's `admin` profile and the alert's Region):

    ```bash
    aws configservice start-configuration-recorder --profile rl-security-admin --region us-east-1 \
      --configuration-recorder-name default
    aws configservice describe-configuration-recorder-status --profile rl-security-readonly \
      --region us-east-1 --query 'ConfigurationRecordersStatus[].[name,recording]' --output text
    ```

    **Expected:** nothing from the first command, then a line with `default` and `True`.
- **Changed or deleted by hand** (a recorder's settings, or its delivery channel; risk low, reversible, a change from `russetleaf-infra`): the recorders and delivery channels of every account and both Regions are in `envs/security` (`modules/config-recorder`, named `default`): plan and apply it, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out (its read-only checks of the clone and the folder first). Its commands, in `~/GitHub/russetleaf-infra/envs/security` with the CLI signed in:

    ```bash
    tofu init
    tofu plan -var-file=security.tfvars -out=security.tfplan
    tofu show -no-color security.tfplan > ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu show -json security.tfplan > /dev/shm/security-plan.json
    AWS_PROFILE=rl-security-admin python3 ../../tools/check_plan.py /dev/shm/security-plan.json; rm -f /dev/shm/security-plan.json
    ```

    **Expected:** `OpenTofu has been successfully initialized!`; a `Plan:` line that changes or adds only the account's `aws_config_configuration_recorder`, `aws_config_delivery_channel` or `aws_config_configuration_recorder_status` in the alert's Region, and destroys nothing; then `0 problem(s)`. After the plan's text is reviewed (searched for secrets first), apply it:

    ```bash
    tofu apply security.tfplan
    rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu plan -no-color -var-file=security.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
    ```

    **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.`; check 2 then shows the recorder recording.
- **Unexplained:** restore the recorder first (the two fixes above), revoke the identity by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsCloudTrailChanged.md`](AwsCloudTrailChanged.md).
