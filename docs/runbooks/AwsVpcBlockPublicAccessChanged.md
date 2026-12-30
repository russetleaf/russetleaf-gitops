# Runbook: AwsVpcBlockPublicAccessChanged

- **Alert:** `AwsVpcBlockPublicAccessChanged`
- **Severity:** warning
- **Components:** VPC Block Public Access, the organization's declarative policy, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1

## Summary

A VPC Block Public Access exclusion was created, changed or deleted, or the account's Block Public Access options changed. The organization's declarative policy (step 2.0) blocks internet access to VPCs; an exclusion opens a VPC or a subnet to the internet.

## Symptoms

`AwsVpcBlockPublicAccessChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A VPC or subnet reachable from the internet: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*VpcBlockPublicAccess.*"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters` names the VPC or subnet and the exclusion's mode.
2. **The account's setting:** signed in to the alert's account (`account_id`) with `read-only`, open the [Amazon VPC console](https://console.aws.amazon.com/vpc/) in the alert's Region and choose **Block public access** in the navigation pane (the screen's label). **Expected:** the setting the organization's declarative policy sets (`envs/org`, `policies/declarative-ec2.json`: internet gateway block mode bidirectional, exclusions allowed), and no exclusion the code does not have. With the AWS CLI instead, after `aws sso login --sso-session russetleaf` ([`aws-procedures.md`](aws-procedures.md#sign-in-with-the-aws-cli)), with the account's `read-only` profile (`rl-onprem-readonly` shown) and the alert's Region:

    ```bash
    aws ec2 describe-vpc-block-public-access-options --profile rl-onprem-readonly --region us-east-1 \
      --query 'VpcBlockPublicAccessOptions.[InternetGatewayBlockMode,State]' --output text
    aws ec2 describe-vpc-block-public-access-exclusions --profile rl-onprem-readonly --region us-east-1 \
      --query 'VpcBlockPublicAccessExclusions[].[ExclusionId,ResourceArn,InternetGatewayExclusionMode,State]' --output text
    ```

    **Expected:** `block-bidirectional`, then no exclusion, or only those the code has.

## Likely causes

- An OpenTofu apply of the declarative policy or of an approved exclusion.
- A hand change during debugging.
- An attacker opening a VPC.

## Fixes

- **An apply:** none (risk none).
- **An exclusion made by hand** (risk low, reversible, a command): no root module holds an exclusion in Phase 1, so delete it, with the ID (`vpcbpa-exclude-...`) from check 2, after `aws sso login --sso-session russetleaf` (the AWS access portal asks for the IAM Identity Center user's name and password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch; then allow the client whose name starts with `botocore-client-`), with the alert's account's `admin` and `read-only` profiles (russetleaf-onprem's shown; `rl-<account code>-admin` and `rl-<account code>-readonly` otherwise) and its Region. First the read-only checks: which account the profile reaches, by its name, and the exclusion:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    ex='<exclusion ID>'
    aws sts get-caller-identity --profile "${p}" --query Arn --output text | cut -d: -f6
    aws organizations describe-account --profile rl-mgmt-readonly \
      --account-id "$(aws sts get-caller-identity --profile "${p}" --query Account --output text)" \
      --query Account.Name --output text
    aws ec2 describe-vpc-block-public-access-exclusions --profile "${ro}" --region "${r}" --exclusion-ids "${ex}" \
      --query 'VpcBlockPublicAccessExclusions[].[ResourceArn,InternetGatewayExclusionMode,State]' --output text
    ```

    **Expected:** `assumed-role/AWSReservedSSO_admin_<suffix>/<session name>`; then the alert's account by its name, `russetleaf-onprem` here (any other name: stop, and set `p` and `ro` to that account's profiles); then the exclusion's VPC or subnet, its mode and `create-complete`. Record the VPC or subnet in the incident thread: what it holds was reachable from the internet while the exclusion stood. Then delete it:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    ex='<exclusion ID>'
    aws ec2 delete-vpc-block-public-access-exclusion --profile "${p}" --region "${r}" \
      --exclusion-id "${ex}" --query 'VpcBlockPublicAccessExclusion.State' --output text
    aws ec2 describe-vpc-block-public-access-exclusions --profile "${ro}" --region "${r}" \
      --exclusion-ids "${ex}" --query 'VpcBlockPublicAccessExclusions[].State' --output text
    ```

    **Expected:** `delete-in-progress`, then, after a minute, `delete-complete` ([delete-vpc-block-public-access-exclusion](https://docs.aws.amazon.com/cli/latest/reference/ec2/delete-vpc-block-public-access-exclusion.html)).
- **The account's options changed** (the mode is not `block-bidirectional`; risk low, reversible, a change from `russetleaf-infra`): the declarative policy in `envs/org` sets them, so plan and apply `envs/org`, which restores the policy and its attachment if either changed, from the workstation. First sign the CLI in:

    ```bash
    aws sso login --sso-session russetleaf
    ```

    `aws sso login` opens the browser at the AWS access portal, which asks, in order, for the IAM Identity Center user's name and then its password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch (no PIN); then allow access for the client whose name starts with `botocore-client-`. **Expected:** `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`. Then the read-only checks of the clone and the folder:

    ```bash
    git -C ~/GitHub/russetleaf-infra fetch origin
    git -C ~/GitHub/russetleaf-infra branch --show-current
    git -C ~/GitHub/russetleaf-infra status -sb | head -1
    direnv exec ~/GitHub/russetleaf-infra/envs/org sh -c '[ -n "${TF_VAR_state_passphrase}" ] && [ -n "${TF_CLI_ARGS_init}" ]' && echo set
    ls ~/GitHub/russetleaf-infra/envs/org/org.tfvars
    ```

    **Expected:** `main`; `## main...origin/main` with no `[behind <n>]` or `[ahead <n>]`; `set` (the variables direnv sets, checked without showing them); then the variables file's path. If the branch is not `main`, commit or stash the work on it first (the clone is shared), then `git -C ~/GitHub/russetleaf-infra switch main`; if it is behind, `git -C ~/GitHub/russetleaf-infra pull --ff-only`. No `set`, after direnv prints `state passphrase not read`, means the sign-in has expired: sign in again and run the block again. Then enter the folder, in a command of its own, since direnv sets the passphrase only when the prompt returns:

    ```bash
    cd ~/GitHub/russetleaf-infra/envs/org
    ```

    **Expected:** direnv prints `direnv: loading` and an `export` line listing `+TF_CLI_ARGS_init` and `+TF_VAR_state_passphrase`. Then plan, save the plan's text and check its JSON:

    ```bash
    export AWS_PROFILE=rl-mgmt-admin
    tofu init
    tofu plan -var-file=org.tfvars -out=org.tfplan
    tofu show -no-color org.tfplan > ~/.local/state/russetleaf/handoff/org-plan.txt
    tofu show -json org.tfplan > /dev/shm/org-plan.json
    python3 ../../tools/check_plan.py /dev/shm/org-plan.json; rm -f /dev/shm/org-plan.json
    ```

    **Expected:** `OpenTofu has been successfully initialized!`; `No changes.`, or a `Plan:` line that changes only the declarative policy or its attachment and destroys nothing; then `0 problem(s)`. Review the plan's text, searching it for secrets first (`grep -ciE 'passphrase|password|secret|token' ~/.local/state/russetleaf/handoff/org-plan.txt`, then each match read for whether it shows a value or only `(sensitive value)`), masking account IDs and addresses in anything shown. **Expected:** `0`, or only `(sensitive value)` matches, and every change one to the declarative policy or its attachment. Then apply the saved plan (`tofu apply` with a saved plan asks for no `yes`):

    ```bash
    tofu apply org.tfplan
    rm org.tfplan ~/.local/state/russetleaf/handoff/org-plan.txt
    tofu plan -no-color -var-file=org.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
    unset AWS_PROFILE
    ```

    **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.`; check 2 then prints `block-bidirectional`. If the plan showed `No changes.` and the mode still differs, the policy holds but the account does not follow it: bring it to the operator, since a declarative policy should enforce the setting. Then leave the folder, so direnv clears the passphrase: `cd ~`. **Expected:** `direnv: unloading`.
- **Unexplained:** delete the exclusion first (above), then revoke the identity that made the change, and follow [`incident-response.md`](incident-response.md). Find the identity's type in check 1's event, the field `detail_userIdentity_type` (its ARN in `detail_userIdentity_arn`), and sign in to the identity's account with the `admin` permission set: open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), expand the account and choose the `admin` permission set's console link. **Expected:** the account menu at the top right shows that account and `admin`. Then, by the identity's type (risk medium, reversible: a key activated again, the inline policy removed, console access enabled again):
    - **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
    - **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): in the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    - **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
    - **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user):** block the user in the management account with the nine steps of the "Unexplained" fix in [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md): the Deny policy on the user's ID, as a service control policy and in the permission sets' inline policies; the removal of the user's assignments; the end of the portal session; and the disabled user. They are the set's longest procedure, kept in that one runbook, and a hand-off copies them from there in full.
    - **`Root`:** the six steps of the "Unexplained" fix in [`AwsRootUserActivity.md`](AwsRootUserActivity.md), for the management account's root user.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsNetworkGatewayChanged.md`](AwsNetworkGatewayChanged.md); [`AwsSecurityGroupChanged.md`](AwsSecurityGroupChanged.md).
