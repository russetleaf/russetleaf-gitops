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

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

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
- **The trail changed or deleted by hand** (risk low, reversible, a change from `russetleaf-infra`): plan and apply `envs/security`, which restores the trail's settings, or creates it again, from the workstation. First sign the CLI in:

    ```bash
    aws sso login --sso-session russetleaf
    ```

    `aws sso login` opens the browser at the AWS access portal, which asks, in order, for the IAM Identity Center user's name and then its password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch (no PIN); then allow access for the client whose name starts with `botocore-client-`. **Expected:** `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`. Then the read-only checks of the clone and the folder:

    ```bash
    git -C ~/GitHub/russetleaf-infra fetch origin
    git -C ~/GitHub/russetleaf-infra branch --show-current
    git -C ~/GitHub/russetleaf-infra status -sb | head -1
    direnv exec ~/GitHub/russetleaf-infra/envs/security sh -c '[ -n "${TF_VAR_state_passphrase}" ] && [ -n "${TF_CLI_ARGS_init}" ]' && echo set
    ls ~/GitHub/russetleaf-infra/envs/security/security.tfvars
    ```

    **Expected:** `main`; `## main...origin/main` with no `[behind <n>]` or `[ahead <n>]`; `set` (the variables direnv sets, checked without showing them); then the variables file's path. If the branch is not `main`, commit or stash the work on it first (the clone is shared), then `git -C ~/GitHub/russetleaf-infra switch main`; if it is behind, `git -C ~/GitHub/russetleaf-infra pull --ff-only`. No `set`, after direnv prints `state passphrase not read`, means the sign-in has expired: sign in again and run the block again. Then enter the folder, in a command of its own, since direnv sets the passphrase only when the prompt returns:

    ```bash
    cd ~/GitHub/russetleaf-infra/envs/security
    ```

    **Expected:** direnv prints `direnv: loading` and an `export` line listing `+TF_CLI_ARGS_init` and `+TF_VAR_state_passphrase`. Then plan, save the plan's text and check its JSON:

    ```bash
    tofu init
    tofu plan -var-file=security.tfvars -out=security.tfplan
    tofu show -no-color security.tfplan > ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu show -json security.tfplan > /dev/shm/security-plan.json
    AWS_PROFILE=rl-security-admin python3 ../../tools/check_plan.py /dev/shm/security-plan.json; rm -f /dev/shm/security-plan.json
    ```

    **Expected:** `OpenTofu has been successfully initialized!`; a `Plan:` line that changes only `aws_cloudtrail.org` (or adds it, after a deletion) and destroys nothing; then `0 problem(s)`. Review the plan's text, searching it for secrets first (`grep -ciE 'passphrase|password|secret|token' ~/.local/state/russetleaf/handoff/security-plan.txt`, then each match read for whether it shows a value or only `(sensitive value)`), masking account IDs and addresses in anything shown. **Expected:** `0`, or only `(sensitive value)` matches, and every change the restore above. Then apply the saved plan (`tofu apply` with a saved plan asks for no `yes`):

    ```bash
    tofu apply security.tfplan
    rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu plan -no-color -var-file=security.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
    ```

    **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.`; check 2 then shows the trail logging. Then leave the folder, so direnv clears the passphrase: `cd ~`. **Expected:** `direnv: unloading`.
- **Unexplained:** restore the trail first (the two fixes above), then revoke the identity that made the change, and follow [`incident-response.md`](incident-response.md); the gap's calls are missing from the record, so GuardDuty's findings and the Config history cover that window. Find the identity's type in check 1's event, the field `detail_userIdentity_type` (its ARN in `detail_userIdentity_arn`), and sign in to the identity's account with the `admin` permission set: open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), expand the account and choose the `admin` permission set's console link. **Expected:** the account menu at the top right shows that account and `admin`. Then, by the identity's type (risk medium, reversible: a key activated again, the inline policy removed, console access enabled again):
    - **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
    - **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): in the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    - **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
    - **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user):** block the user in the management account with the nine steps of the "Unexplained" fix in [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md): the Deny policy on the user's ID, as a service control policy and in the permission sets' inline policies; the removal of the user's assignments; the end of the portal session; and the disabled user. They are the set's longest procedure, kept in that one runbook, and a hand-off copies them from there in full.
    - **`Root`:** the six steps of the "Unexplained" fix in [`AwsRootUserActivity.md`](AwsRootUserActivity.md), for the management account's root user.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, for any `StopLogging` or `DeleteTrail` not made by an apply.

## Related

[`AwsConfigChanged.md`](AwsConfigChanged.md); [`AwsKmsKeyDisabledOrScheduledForDeletion.md`](AwsKmsKeyDisabledOrScheduledForDeletion.md).
