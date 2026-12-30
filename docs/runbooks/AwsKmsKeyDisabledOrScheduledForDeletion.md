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

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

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
    2. **Confirm no change remains:** plan the root module that owns the key (`envs/security` for the trail's, Config's and the alerts' keys; `envs/onprem` for russetleaf-onprem's), from the workstation. First sign the CLI in:

        ```bash
        aws sso login --sso-session russetleaf
        ```

        `aws sso login` opens the browser at the AWS access portal, which asks, in order, for the IAM Identity Center user's name and then its password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch (no PIN); then allow access for the client whose name starts with `botocore-client-`. **Expected:** `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`. Then the read-only checks of the clone and the folder, here for `envs/security` (for `envs/onprem`, its folder and `onprem.auto.tfvars` in the last two lines):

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

        **Expected:** direnv prints `direnv: loading` and an `export` line listing `+TF_CLI_ARGS_init` and `+TF_VAR_state_passphrase`. For `envs/onprem` only, bring up the WireGuard tunnel (the Talos provider reads the nodes) and read its seven variables from Bitwarden, as the folder's `README.md` ("Part 1: Prerequisites") sets them:

        ```bash
        nmcli connection up rl-onprem-vpn
        export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
        [ "$(bw status | jq -r .status)" = unlocked ] && echo "Bitwarden unlocked" || echo "Bitwarden LOCKED"
        ```

        **Expected:** `Connection successfully activated`, then `Bitwarden unlocked` or `Bitwarden LOCKED`. Only on `Bitwarden LOCKED`, run `export BW_SESSION="$(bw unlock --raw)"` as a command on its own, since it prompts for the **master password of the project's Bitwarden account**, kept from memory only. Then:

        ```bash
        bw sync
        cf_item='Cloudflare russetleaf - rl-onprem-opentofu API token'
        export CLOUDFLARE_API_TOKEN="$(bw get password "${cf_item}")"
        export TF_VAR_cloudflare_account_id="$(bw get item "${cf_item}" | jq -r '.fields[]? | select(.name == "Account ID") | .value')"
        export TF_VAR_cloudflare_zone_id="$(bw get item "${cf_item}" | jq -r '.fields[]? | select(.name == "Zone ID") | .value')"
        export TF_VAR_operator_email="$(bw get username 'Google Workspace russetleaf - operator login')"
        export TF_VAR_google_oauth_client_id="$(bw get username 'Google Workspace russetleaf - rl-onprem-access OAuth client')"
        export TF_VAR_google_oauth_client_secret="$(bw get password 'Google Workspace russetleaf - rl-onprem-access OAuth client')"
        export TF_VAR_slack_onprem_alerts_webhook_url="$(bw get notes 'Slack russetleaf #rl-onprem-alerts - incoming webhook')"
        unset cf_item
        for v in TF_VAR_state_passphrase CLOUDFLARE_API_TOKEN TF_VAR_cloudflare_account_id TF_VAR_cloudflare_zone_id TF_VAR_operator_email TF_VAR_google_oauth_client_id TF_VAR_google_oauth_client_secret TF_VAR_slack_onprem_alerts_webhook_url; do
          [ -n "${!v}" ] && echo "${v} set" || echo "${v} EMPTY"
        done
        ```

        **Expected:** `Syncing complete.`, then each of the eight names followed by `set`; an `EMPTY` means its Bitwarden item or field was not found. Then plan, save the plan's text and check its JSON, here for `envs/security` (for `envs/onprem`: `tofu plan -out=onprem.tfplan` with no `-var-file`, `onprem.tfplan` and `onprem-plan` in the file names, and `AWS_PROFILE=rl-onprem-admin` on the check):

        ```bash
        tofu init
        tofu plan -var-file=security.tfvars -out=security.tfplan
        tofu show -no-color security.tfplan > ~/.local/state/russetleaf/handoff/security-plan.txt
        tofu show -json security.tfplan > /dev/shm/security-plan.json
        AWS_PROFILE=rl-security-admin python3 ../../tools/check_plan.py /dev/shm/security-plan.json; rm -f /dev/shm/security-plan.json
        ```

        **Expected:** `No changes.` and `0 problem(s)`: then delete the saved plan and its text (`rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt`). If the plan changes the key (its `is_enabled`, for example), review the plan's text, searching it for secrets first (`grep -ciE 'passphrase|password|secret|token' ~/.local/state/russetleaf/handoff/security-plan.txt`, then each match read for whether it shows a value or only `(sensitive value)`), masking account IDs and addresses in anything shown. **Expected:** `0`, or only `(sensitive value)` matches, and every change one to the key. Then apply the saved plan (`tofu apply` with a saved plan asks for no `yes`):

        ```bash
        tofu apply security.tfplan
        rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt
        tofu plan -no-color -var-file=security.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
        ```

        **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.` Then leave the folder, so direnv clears the passphrase: `cd ~` (**Expected:** `direnv: unloading`); after `envs/onprem`, also `bw lock` and `unset BW_SESSION CLOUDFLARE_API_TOKEN TF_VAR_cloudflare_account_id TF_VAR_cloudflare_zone_id TF_VAR_operator_email TF_VAR_google_oauth_client_id TF_VAR_google_oauth_client_secret TF_VAR_slack_onprem_alerts_webhook_url`.
- **Unexplained:** cancel and enable first (step 1 above), then revoke the identity that made the change, and follow [`incident-response.md`](incident-response.md). Find the identity's type in check 1's event, the field `detail_userIdentity_type` (its ARN in `detail_userIdentity_arn`), and sign in to the identity's account with the `admin` permission set: open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), expand the account and choose the `admin` permission set's console link. **Expected:** the account menu at the top right shows that account and `admin`. Then, by the identity's type (risk medium, reversible: a key activated again, the inline policy removed, console access enabled again):
    - **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
    - **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): in the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    - **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
    - **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user):** block the user in the management account with the nine steps of the "Unexplained" fix in [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md): the Deny policy on the user's ID, as a service control policy and in the permission sets' inline policies; the removal of the user's assignments; the end of the portal session; and the disabled user. They are the set's longest procedure, kept in that one runbook, and a hand-off copies them from there in full.
    - **`Root`:** the six steps of the "Unexplained" fix in [`AwsRootUserActivity.md`](AwsRootUserActivity.md), for the management account's root user.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, when no planned retirement explains the change.

## Related

[`AwsCloudTrailChanged.md`](AwsCloudTrailChanged.md); the [cryptography inventory](https://docs.russetleaf.dev/security/cryptography/).
