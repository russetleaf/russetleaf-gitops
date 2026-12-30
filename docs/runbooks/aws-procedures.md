# Runbook: AWS procedures shared by the AWS alerts

- **Alert:** none (the procedures the `Aws*` runbooks share)
- **Severity:** warning
- **Components:** Grafana's organization **Security**, the AWS access portal, IAM Identity Center, the AWS CLI, OpenTofu's root modules in `russetleaf-infra`
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)

## Summary

The sign-ins, the OpenTofu plan and apply, and the revocation of an identity that the sixteen `Aws*` runbooks use, kept here as the reference their copies are checked against. Each `Aws*` runbook carries the steps it needs in full (the sign-ins, the read-only checks of the clone and the folder, the plan and apply, the revocation of an identity), so that it is followed without this page, as `AGENTS.md` asks of every procedure handed to the operator ("Never point to a procedure instead of giving it", under "Hand-offs"). A change to a procedure here is made in the same pull request to every runbook that copies it. The blocking of an IAM Identity Center user (the nine steps of the "Unexplained" fix in [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md)) and the root user's own fixes (the six steps of the "Unexplained" fix in [`AwsRootUserActivity.md`](AwsRootUserActivity.md)) are written in those two runbooks, which are their reference, and copied in full into every `Aws*` runbook whose fixes revoke an identity; a change to either is made in the same pull request to every copy. In Phase 1 no root module manages a VPC or its network resources, so no runbook has a plan and apply of one: Phase 3's `envs/aws` is applied only by its CI workflows (the [Phase 3 step 1.3 spec](https://docs.russetleaf.dev/specs/phase-3/1.3-network/)), and the step that builds it adds its steps to the network runbooks.

## Symptoms

None of its own: an `Aws*` alert in `#rl-security` leads here.

## Impact

None of its own; each alert's runbook sets the incident's severity (SEV1, SEV2 or SEV3, in [`incident-response.md`](incident-response.md)).

## Checks

### Grafana sign-in

1. Open `https://monitoring.russetleaf.dev` in Firefox. Cloudflare Access asks for an email address: enter the operator's Workspace address, the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`, and choose **Send login code**.

    **Expected:** "A code has been emailed to you." The email comes from `noreply@notify.cloudflare.com` to the operator's Workspace mailbox; the code expires 10 minutes after it is requested ([Cloudflare One-time PIN login](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/)).
2. Enter the code from that email and choose **Sign in**.

    **Expected:** Grafana's sign-in page. "That account does not have access." means another address was entered; "This One-Time PIN has already been used" offers **Request new code**.
3. Sign in to Grafana with the user name `admin` and the password copied from the Bitwarden item `rl-onprem - Grafana admin login` (the admin account behind Cloudflare Access until step 4.7 replaces it with Google sign-in through Dex; the step 4.4 spec, decision 4).

    **Expected:** Grafana's home page, signed in as `admin`.
4. Switch to the organization **Security** with the organization switcher at the top of the menu, then open **Explore** and choose the data source **Loki**.

    **Expected:** the organization switcher shows **Security**, and **Loki** is the selected data source. If the organization **Security** is missing, follow [`grafana-security-org-missing.md`](grafana-security-org-missing.md) before any `Aws*` query.

### Sign in to an AWS account in the console

The account and permission set each runbook names, through IAM Identity Center:

1. Open the AWS access portal, `https://russetleaf.awsapps.com/start`, and sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`: the portal asks, in order, for the user's name and then its password, both copied from that item, then a YubiKey touch (`yubikey-primary`, or `yubikey-backup`).

    **Expected:** the portal lists the organization's accounts.
2. Expand the account the runbook names and choose the console link of the permission set it names: `read-only` for a check, `admin` for a fix.

    | Account | Holds |
    | --- | --- |
    | `russetleaf-management` | The Organization, its policies and IAM Identity Center |
    | `russetleaf-security-tooling` | The delegated administrator of CloudTrail, GuardDuty and Security Hub, and the organization trail `rl-org-trail` |
    | `russetleaf-log-archive` | The organization trail's bucket and the access-log buckets |
    | `russetleaf-shared-services` | The OpenTofu state and its passphrase |
    | `russetleaf-onprem` | The on-premises cluster's AWS resources |
    | `russetleaf-backup` | The backup vaults |
    | `russetleaf-policy-test` | The Policy Staging OU's test account |

    **Expected:** the console opens, and the account menu at the top right shows the account and the permission set chosen. If it shows another account or role, sign out and choose again from the portal.
3. Check the Region: the navigation bar shows **United States (N. Virginia)**, `us-east-1`, unless the alert's `aws_region` names `us-west-2`; on global pages (IAM, Organizations) it shows **Global**. If it differs, choose the Region name and then the alert's Region.

    **Expected:** the alert's Region.

### Sign in with the AWS CLI

```bash
aws sso login --sso-session russetleaf
aws sts get-caller-identity --profile rl-mgmt-admin --query Arn --output text
```

`aws sso login` opens the browser at the AWS access portal, which asks, in order, for the IAM Identity Center user's name and then its password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch (no PIN); then allow access for the client whose name starts with `botocore-client-`.

**Expected:** `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`, then an ARN with `assumed-role/AWSReservedSSO_admin_`. Every profile the runbooks use (`rl-<account code>-admin` and `rl-<account code>-readonly`: `mgmt`, `security`, `logs`, `shared`, `onprem`, `backup`, `policytest`) shares this session, so no further sign-in is needed.

## Likely causes

Not applicable: each alert's runbook lists its causes.

## Fixes

### Plan and apply a root module

A fix that restores a resource to its code plans and applies the root module that owns it, from the workstation, as `AGENTS.md` sets out for a root module that CI does not plan: the plan's text saved for review, its JSON checked with `tools/check_plan.py` in memory and deleted at once, and the apply only after `0 problem(s)`. Risk low, reversible (a second apply of the previous code undoes it), a change made from `russetleaf-infra`'s `main`.

| Root module | Owns (for the `Aws*` alerts) | Variables file | Profile for `check_plan.py` |
| --- | --- | --- | --- |
| `envs/org` | The Organization, its SCPs, RCPs and declarative policies (VPC Block Public Access among them), IAM Identity Center's permission sets and assignments, the delegated administrators | `org.tfvars` | `rl-mgmt-admin` |
| `envs/security` | The organization trail `rl-org-trail` and its bucket, the AWS Config recorders and their delivery channels, GuardDuty, Security Hub, the KMS keys of the trail, Config and the alerts | `security.tfvars` | `rl-security-admin` |
| `envs/onprem` | russetleaf-onprem's IAM user, KMS key and buckets | `onprem.auto.tfvars` (loaded by itself) | `rl-onprem-admin` |

To find the root module of a resource not in the table, search the code for its name: `git -C ~/GitHub/russetleaf-infra grep -l '<resource name>' -- envs/`. **Expected:** files under one `envs/<module>/` folder. No root module manages a VPC, subnet, route table, network ACL, internet gateway or security group in Phase 1 (the default VPCs are deleted, step 2.0), so a change to one of these is never undone by an apply: the runbook's own commands remove it.

1. **Sign in with the AWS CLI,** as in "Sign in with the AWS CLI" above.
2. **Check the clone and the folder (read-only),** here for `envs/security` (for `envs/org`, `envs/org` and `org.tfvars`; for `envs/onprem`, `envs/onprem` and `onprem.auto.tfvars`):

    ```bash
    git -C ~/GitHub/russetleaf-infra fetch origin
    git -C ~/GitHub/russetleaf-infra branch --show-current
    git -C ~/GitHub/russetleaf-infra status -sb | head -1
    direnv exec ~/GitHub/russetleaf-infra/envs/security sh -c '[ -n "${TF_VAR_state_passphrase}" ] && [ -n "${TF_CLI_ARGS_init}" ]' && echo set
    ls ~/GitHub/russetleaf-infra/envs/security/security.tfvars
    ```

    **Expected:** `main`; `## main...origin/main` with no `[behind <n>]` or `[ahead <n>]`; `set` (the variables direnv sets, checked without showing them); then the variables file's path. If the branch is not `main`, commit or stash the work on it first (the clone is shared), then `git -C ~/GitHub/russetleaf-infra switch main`; if it is behind, `git -C ~/GitHub/russetleaf-infra pull --ff-only`. No `set`, after direnv prints `state passphrase not read: run aws sso login --sso-session russetleaf, then direnv reload`, means the sign-in has expired: sign in again (step 1) and run the block again; `is blocked. Run direnv allow` means the folder's `.envrc` was never allowed: run `direnv allow ~/GitHub/russetleaf-infra/envs/security` once.
3. **Enter the folder,** in a command of its own, since direnv sets the state passphrase only when the prompt returns (here for `envs/security`; use the folder of the module the runbook names):

    ```bash
    cd ~/GitHub/russetleaf-infra/envs/security
    ```

    **Expected:** direnv prints `direnv: loading` and an `export` line listing `+TF_CLI_ARGS_init` and `+TF_VAR_state_passphrase` (names only, never values).

    **For `envs/onprem` only,** its plan also needs the WireGuard tunnel (the Talos provider reads the nodes) and seven variables from Bitwarden, eight with the state passphrase, as the folder's `README.md` ("Part 1: Prerequisites") sets them. First the tunnel and the Bitwarden CLI's state:

    ```bash
    nmcli connection up rl-onprem-vpn
    export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
    [ "$(bw status | jq -r .status)" = unlocked ] && echo "Bitwarden unlocked" || echo "Bitwarden LOCKED"
    ```

    **Expected:** `Connection successfully activated`, then `Bitwarden unlocked` or `Bitwarden LOCKED`. Only on `Bitwarden LOCKED`, unlock it with this command on its own, since it prompts: `bw unlock` asks for the **master password of the project's Bitwarden account**, kept from memory only, never in Bitwarden:

    ```bash
    export BW_SESSION="$(bw unlock --raw)"
    ```

    **Expected:** no output. Then the seven variables, read without showing them, and the check of all eight:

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

    **Expected:** `Syncing complete.`, then each of the eight names followed by `set`:

    | Variable | Read from |
    | --- | --- |
    | `TF_VAR_state_passphrase` | direnv, from the Secrets Manager secret `rl/org/opentofu/state-passphrase` in russetleaf-shared-services |
    | `CLOUDFLARE_API_TOKEN` | The **Password** of the Bitwarden item `Cloudflare russetleaf - rl-onprem-opentofu API token` |
    | `TF_VAR_cloudflare_account_id` | The field **Account ID** of the same item |
    | `TF_VAR_cloudflare_zone_id` | The field **Zone ID** of the same item |
    | `TF_VAR_operator_email` | The **Username** of the Bitwarden item `Google Workspace russetleaf - operator login` |
    | `TF_VAR_google_oauth_client_id` | The **Username** of the Bitwarden item `Google Workspace russetleaf - rl-onprem-access OAuth client` |
    | `TF_VAR_google_oauth_client_secret` | The **Password** of the same item |
    | `TF_VAR_slack_onprem_alerts_webhook_url` | The **Notes** of the Bitwarden item `Slack russetleaf #rl-onprem-alerts - incoming webhook` |

    A name followed by `EMPTY` means its item or field was not found: check the item's exact name in Bitwarden before going further. After step 7, lock Bitwarden and clear them: `bw lock`, then `unset BW_SESSION CLOUDFLARE_API_TOKEN TF_VAR_cloudflare_account_id TF_VAR_cloudflare_zone_id TF_VAR_operator_email TF_VAR_google_oauth_client_id TF_VAR_google_oauth_client_secret TF_VAR_slack_onprem_alerts_webhook_url`.
4. **Plan, save the text, check the JSON** (for `envs/security`; for `envs/org`, run `export AWS_PROFILE=rl-mgmt-admin` first and use `org.tfvars`, `org.tfplan` and `org-plan`; for `envs/onprem`, no variables file and `AWS_PROFILE=rl-onprem-admin` on the check):

    ```bash
    tofu init
    tofu plan -var-file=security.tfvars -out=security.tfplan
    tofu show -no-color security.tfplan > ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu show -json security.tfplan > /dev/shm/security-plan.json
    AWS_PROFILE=rl-security-admin python3 ../../tools/check_plan.py /dev/shm/security-plan.json; rm -f /dev/shm/security-plan.json
    ```

    **Expected:** `OpenTofu has been successfully initialized!`; the plan's `Plan:` line, changing only the resource the runbook restores (an `update in-place` of the trail, the recorder or the key, for example), with nothing destroyed; then `0 problem(s)`. A plan that destroys or replaces anything, or changes resources the alert does not name, is not applied: stop, record it in the incident thread, and bring it to the operator.
5. **Review the plan's text:** the reviewer (the operator, or an agent asked to) searches `~/.local/state/russetleaf/handoff/security-plan.txt` for secrets first (`grep -ciE 'passphrase|password|secret|token' ~/.local/state/russetleaf/handoff/security-plan.txt`, then each match read for whether it shows a value or only `(sensitive value)`), masks account IDs and addresses in anything shown, and reads every change.

    **Expected:** `0`, or only `(sensitive value)` matches; every change is the restore the runbook names.
6. **Apply the saved plan:**

    ```bash
    tofu apply security.tfplan
    rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu plan -no-color -var-file=security.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
    ```

    `tofu apply` with a saved plan applies it without asking for `yes`. **Expected:** `Apply complete! Resources: <n> added, <n> changed, <n> destroyed.`, with the numbers of the plan's `Plan:` line; then `No changes. Your infrastructure matches the configuration.` If the second plan shows changes, something changed the resource again since the first plan: treat the alert as unexplained.
7. **Leave the folder,** so direnv clears the passphrase, and, after an `envs/org` apply, clear the profile:

    ```bash
    unset AWS_PROFILE
    cd ~
    ```

    **Expected:** direnv prints `direnv: unloading` and clears the folder's variables. Record the apply, with its time and the `Apply complete!` line, in the incident thread.

### Revoke an identity

Find the identity's type in the alert's query, the field `detail_userIdentity_type` (and its ARN in `detail_userIdentity_arn`), then sign in to the identity's account with the `admin` permission set, as in "Sign in to an AWS account in the console" above. Risk medium, reversible (each step can be undone: an access key activated again, the inline policy removed, the user enabled again).

- **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
- **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): on the same **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (the russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user.
- **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
- **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user):** the Deny policy on the user's ID, the removal of the user's assignments, the end of the portal session and the disabled user, in the management account, as the "Fixes" section of [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md) sets out ("Unexplained", steps 1 to 9), its reference text; each `Aws*` runbook that revokes an identity carries the nine steps in full.
- **`Root`:** the root user's own fixes, in the "Fixes" section of [`AwsRootUserActivity.md`](AwsRootUserActivity.md) ("Unexplained", steps 1 to 6), its reference text; each `Aws*` runbook that revokes an identity carries the six steps in full.

Then follow [`incident-response.md`](incident-response.md).

## Escalation

Each alert's runbook says when to declare an incident. A procedure here that does not reach its **Expected** result is recorded in the incident thread and brought to the operator before the next step.

## Related

The sixteen `Aws*` runbooks in this folder; [`incident-response.md`](incident-response.md); the [AWS management account setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/aws-management-account/) (Part 2, steps 6 and 9: the IAM Identity Center user and the CLI profile); `envs/org/README.md`, `envs/security/README.md` and `envs/onprem/README.md` in `russetleaf-infra` (each root module's own run).

## References

The official pages these steps follow, each checked on the date shown.

- Cloudflare: ["One-time PIN login"](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/) (**Send login code**, **Sign in**), checked 2026-12-29
- AWS: ["Manage passwords for IAM users"](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html) (**Manage console access**, **Revoke active console sessions**, **Disable access**), checked 2026-12-29
- AWS: ["How an IAM administrator can manage IAM user access keys"](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html) (**Actions**, **Deactivate**), checked 2026-12-29
- AWS: ["Revoke IAM role temporary security credentials"](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html), checked 2026-12-29
