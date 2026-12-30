# Runbook: AwsIamPolicyChanged

- **Alert:** `AwsIamPolicyChanged`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.4

## Summary

An IAM policy was created, versioned, written inline, attached, detached or deleted. Policies change through OpenTofu (`russetleaf-infra`) and IAM Identity Center's provisioning of permission sets; a change by any other identity is a possible privilege escalation or a way back in.

## Symptoms

`AwsIamPolicyChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A wider grant may let an identity do more than its task: **SEV2** when the change is not explained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

1. **The change, with what it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="iam.amazonaws.com" | detail_recipientAccountId="<the account>" | detail_eventName="<the call>"
    ```

    **Expected:** the identity is an OpenTofu apply recorded at that time (the root module's profile, in the session's record), or IAM Identity Center's service (`sso.amazonaws.com` in `detail_userIdentity_invokedBy` or `detail_sourceIPAddress`). `detail_requestParameters` names the role, user or policy and the policy written.
2. **OpenTofu's view:** find the root module that owns the role, user or policy that `detail_requestParameters` names, and plan it without applying, with the steps of "A hand change to a resource in the code" under "Fixes" below up to the plan's review (the sign-in, the read-only checks, the folder, the plan), stopping before `tofu apply`:

    ```bash
    git -C ~/GitHub/russetleaf-infra grep -l '<role, user or policy name>' -- envs/
    ```

    **Expected:** files under one `envs/<module>/` folder (`envs/org` for IAM Identity Center's permission sets, whose roles are named `AWSReservedSSO_<permission set>_<id>`; `envs/security` or `envs/onprem` for the roles and the user they create). Its plan then shows `No changes.` if an apply made the change, or the change to undo if someone else did. No match means the role, user or policy is not in the code: a hand-made one, to remove under "Fixes".

## Likely causes

- An OpenTofu apply.
- IAM Identity Center provisioning a permission set's role in an account.
- A hand change in the console during debugging.
- An attacker granting themselves access.

## Fixes

- **An apply or a provisioning:** none (risk none).
- **A hand change to a resource in the code** (risk low, reversible, a change from `russetleaf-infra`): plan and apply the root module check 2 found, from the workstation, or, if the change is wanted, bring it into the code by a pull request instead. First sign the CLI in:

    ```bash
    aws sso login --sso-session russetleaf
    ```

    `aws sso login` opens the browser at the AWS access portal, which asks, in order, for the IAM Identity Center user's name and then its password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch (no PIN); then allow access for the client whose name starts with `botocore-client-`. **Expected:** `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`. Then the read-only checks of the clone and the folder, here for `envs/security` (for `envs/org`, its folder and `org.tfvars` in the last two lines; for `envs/onprem`, its folder and `onprem.auto.tfvars`):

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

    **Expected:** `Syncing complete.`, then each of the eight names followed by `set`; an `EMPTY` means its Bitwarden item or field was not found. Then plan, save the plan's text and check its JSON, here for `envs/security` (for `envs/org`: `export AWS_PROFILE=rl-mgmt-admin` first, `org.tfvars`, `org.tfplan` and `org-plan` in the file names, and no `AWS_PROFILE=` on the check; for `envs/onprem`: `tofu plan -out=onprem.tfplan` with no `-var-file`, `onprem.tfplan` and `onprem-plan` in the file names, and `AWS_PROFILE=rl-onprem-admin` on the check):

    ```bash
    tofu init
    tofu plan -var-file=security.tfvars -out=security.tfplan
    tofu show -no-color security.tfplan > ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu show -json security.tfplan > /dev/shm/security-plan.json
    AWS_PROFILE=rl-security-admin python3 ../../tools/check_plan.py /dev/shm/security-plan.json; rm -f /dev/shm/security-plan.json
    ```

    **Expected:** `OpenTofu has been successfully initialized!`; a `Plan:` line that changes only the policy `detail_requestParameters` names (an `update in-place`, or a policy attachment added back or removed) and destroys nothing else; then `0 problem(s)`. Review the plan's text, searching it for secrets first (`grep -ciE 'passphrase|password|secret|token' ~/.local/state/russetleaf/handoff/security-plan.txt`, then each match read for whether it shows a value or only `(sensitive value)`), masking account IDs and addresses in anything shown. **Expected:** `0`, or only `(sensitive value)` matches, and every change the restore above. Then apply the saved plan (`tofu apply` with a saved plan asks for no `yes`):

    ```bash
    tofu apply security.tfplan
    rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu plan -no-color -var-file=security.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
    ```

    **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.` Then leave the folder, so direnv clears the passphrase: `cd ~` (**Expected:** `direnv: unloading`); after `envs/org`, also `unset AWS_PROFILE`; after `envs/onprem`, also `bw lock` and `unset BW_SESSION CLOUDFLARE_API_TOKEN TF_VAR_cloudflare_account_id TF_VAR_cloudflare_zone_id TF_VAR_operator_email TF_VAR_google_oauth_client_id TF_VAR_google_oauth_client_secret TF_VAR_slack_onprem_alerts_webhook_url`.
- **A policy no code holds** (a hand-made policy or attachment; risk low, reversible, console steps): in the alert's account with the `admin` permission set (the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, its name, then its password, then a YubiKey touch; then the account's `admin` console link), open the [IAM console](https://console.aws.amazon.com/iam/) ([Adding and removing IAM identity permissions](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_manage-attach-detach.html)). For a **managed policy**, choose **Policies** in the navigation pane, select the radio button next to the policy's name, choose **Actions**, then **Detach**, select the role or user `detail_requestParameters` names, and choose **Detach policy**. For an **inline policy**, choose **Roles** or **Users**, then the role's or user's name, the **Permissions** tab, select the checkbox next to the policy and choose **Remove**, then **Remove** in the confirmation box. **Expected:** the role's or user's **Permissions** tab no longer lists the policy. A role of IAM Identity Center (`AWSReservedSSO_`) cannot be edited in IAM: its permission set is changed in `envs/org` instead.

    With the AWS CLI instead, after `aws sso login --sso-session russetleaf` (as above), with the alert's account's `admin` and `read-only` profiles (russetleaf-onprem's shown; `rl-<account code>-admin` and `rl-<account code>-readonly` otherwise; IAM is global, so no Region) and the role and policy from check 1. First the read-only checks: which account the profile reaches, by its name, the role's policies, the inline policy's document, and every identity the managed policy is attached to:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    role='<role name>'
    aws sts get-caller-identity --profile "${p}" --query Arn --output text | cut -d: -f6
    aws organizations describe-account --profile rl-mgmt-readonly \
      --account-id "$(aws sts get-caller-identity --profile "${p}" --query Account --output text)" \
      --query Account.Name --output text
    aws iam list-attached-role-policies --profile "${ro}" --role-name "${role}" \
      --query 'AttachedPolicies[].PolicyArn' --output text
    aws iam list-role-policies --profile "${ro}" --role-name "${role}" --query PolicyNames --output text
    ```

    **Expected:** `assumed-role/AWSReservedSSO_admin_<suffix>/<session name>`; then the alert's account by its name, `russetleaf-onprem` here (any other name: stop, and set `p` and `ro` to that account's profiles); then the role's managed policy ARNs and inline policy names, the one check 1 names among them. Then, for a managed policy, every identity it is attached to, and, for an inline policy, its document, recorded in the incident thread before the removal:

    ```bash
    ro=rl-onprem-readonly
    role='<role name>'
    aws iam list-entities-for-policy --profile "${ro}" --policy-arn '<policy ARN>' \
      --query '[PolicyRoles[].RoleName,PolicyUsers[].UserName,PolicyGroups[].GroupName]' --output text
    aws iam get-role-policy --profile "${ro}" --role-name "${role}" --policy-name '<policy name>' \
      --query PolicyDocument --output json
    ```

    **Expected:** the roles, users and groups the managed policy is attached to (each one a grant to remove, not only the role check 1 names), and the inline policy's JSON (run only the line for the policy's kind; `NoSuchEntity` means the name is wrong). Then remove it and check:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    role='<role name>'
    aws iam detach-role-policy --profile "${p}" --role-name "${role}" --policy-arn '<policy ARN>'
    aws iam delete-role-policy --profile "${p}" --role-name "${role}" --policy-name '<policy name>'
    aws iam list-attached-role-policies --profile "${ro}" --role-name "${role}" \
      --query 'AttachedPolicies[].PolicyArn' --output text
    aws iam list-role-policies --profile "${ro}" --role-name "${role}" --query PolicyNames --output text
    ```

    Run the detach for a managed policy, the delete for an inline one. **Expected:** nothing from the detach or the delete, then lists without the policy. For a user, the same commands take `--user-name` with `detach-user-policy`, `delete-user-policy`, `list-attached-user-policies` and `list-user-policies`.
- **Unexplained:** remove the grant first (one of the two fixes above), then revoke the identity that made it, and follow [`incident-response.md`](incident-response.md). Find the identity's type in check 1's event, the field `detail_userIdentity_type` (its ARN in `detail_userIdentity_arn`), and sign in to the identity's account with the `admin` permission set: open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), expand the account and choose the `admin` permission set's console link. **Expected:** the account menu at the top right shows that account and `admin`. Then, by the identity's type (risk medium, reversible: a key activated again, the inline policy removed, console access enabled again):
    - **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
    - **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): in the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    - **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
    - **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user):** block the user in the management account with the nine steps of the "Unexplained" fix in [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md): the Deny policy on the user's ID, as a service control policy and in the permission sets' inline policies; the removal of the user's assignments; the end of the portal session; and the disabled user. They are the set's longest procedure, kept in that one runbook, and a hand-off copies them from there in full.
    - **`Root`:** the six steps of the "Unexplained" fix in [`AwsRootUserActivity.md`](AwsRootUserActivity.md), for the management account's root user.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when neither an apply nor IAM Identity Center made the change.

## Related

[`AwsBreakGlassSession.md`](AwsBreakGlassSession.md); [`AwsRootUserActivity.md`](AwsRootUserActivity.md).
