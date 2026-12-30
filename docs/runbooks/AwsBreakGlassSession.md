# Runbook: AwsBreakGlassSession

- **Alert:** `AwsBreakGlassSession`
- **Severity:** warning
- **Components:** IAM Identity Center, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; the step 2.1b spec, decision 8

## Summary

A session of the break-glass permission set's role started (`AssumeRoleWithSAML` for a role named `AWSReservedSSO_break-glass_<id>`), in the console or the CLI. Step 2.1b's EventBridge alert covers the break-glass console sign-ins; this alert covers every session, the CLI ones included.

## Symptoms

`AwsBreakGlassSession` in `#rl-security`, naming the user, the account and the source address.

## Impact

Full administrator access to the account: **SEV1** unless the operator started it for a recorded test or an incident.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

1. **What the session did:** the session's calls carry the role's name in their identity.

    ```logql
    {job="aws-cloudtrail"} | json | detail_userIdentity_arn=~".*AWSReservedSSO_break-glass_.*"
    ```

    **Expected:** the calls of the recorded test or incident, from the operator's address.
2. **Ask the operator** whether a break-glass test or an incident is under way.

## Likely causes

- The break-glass test, recorded beforehand.
- An incident in which IAM Identity Center's normal access failed.
- A stolen break-glass credential.

## Fixes

- **A test or an incident:** none; note the alert in its record (risk none).
- **Unexplained** (risk medium, reversible): the role `AWSReservedSSO_break-glass_<id>` is one IAM Identity Center owns, so its sessions are not revoked in the IAM console; AWS's procedure blocks the user's active role sessions with a Deny policy on the user's ID, then ends the user's access in IAM Identity Center ([Revoke user access](https://docs.aws.amazon.com/singlesignon/latest/userguide/revoke-user-permissions.html); [Use a Deny policy to revoke active user permissions](https://docs.aws.amazon.com/singlesignon/latest/userguide/prereqs-revoking-user-permissions.html)). The Deny policy reaches the member accounts as a service control policy (step 4), and the management account through the inline policy of each permission set the user holds there (step 5), since "SCPs don't affect users or roles in the management account" ([Service control policies](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html)). Whether the service control policy is deployed in advance with a placeholder ID, as AWS recommends, is a decision pending the operator (the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 8); until it is answered, both paths apply: step 4 creates the policy during the incident when it is not yet deployed, and edits the policy deployed in advance when it is. In the management account, in this order:
    1. **Sign in as someone other than the user being blocked:** the Deny policy matches the user's ID, so a responder signed in as that user loses their own session at step 4 or 5.
        - **When the alert names another user:** open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (the portal asks for the user's name, then its password, both from that item, then a YubiKey touch), expand `russetleaf-management` and choose the `admin` permission set's console link ([AWS management account setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/aws-management-account/), Part 6, step 1).
        - **When the alert names the operator's own IAM Identity Center user** (the directory holds only that user, so a stolen break-glass credential is that user's): sign in as the management account's root user instead. Open `https://console.aws.amazon.com/`, choose **Root user**, enter the **Username** of the Bitwarden item `AWS russetleaf-management - root login` under **Root user email address**, choose **Next**, enter the item's **Password** and choose **Sign in**, then touch the YubiKey the browser asks for (`yubikey-primary` or `yubikey-backup`) ([AWS management account setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/aws-management-account/), Part 1, step 7). Root has no access keys, so this responder follows the console paths below, never the AWS CLI alternatives, which sign in through the user being blocked.

        **Expected:** the account menu at the top right shows `russetleaf-management`, with the `admin` role or the root user. If it shows another account or the user being blocked, sign out and sign in again as above.

        **For the AWS CLI alternatives below** (only when signed in as someone other than the user being blocked, never as root): sign the CLI in before the first command. `aws sso login` opens the browser at the AWS access portal, `https://russetleaf.awsapps.com/start`, which asks, in this order, for the IAM Identity Center user's name and its password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch (no PIN); then allow access for the client whose name starts with `botocore-client-` ([AWS management account setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/aws-management-account/), Part 2, step 9):

        ```bash
        aws sso login --profile rl-mgmt-admin
        aws sts get-caller-identity --profile rl-mgmt-admin --query Arn --output text
        ```

        **Expected:** `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`, then an ARN of the form `arn:aws:sts::<management account ID>:assumed-role/AWSReservedSSO_admin_<suffix>/<session name>`, whose session name is not the user being blocked. If the session name is that user, stop and use the console paths only.
    2. **Check the prerequisites (read-only):** service control policies "are available only in an organization that has all features enabled", and a policy type must be enabled before a policy of that type can be created ([Service control policies](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html); [Enabling a policy type](https://docs.aws.amazon.com/organizations/latest/userguide/enable-policy-type.html)). Open the AWS Organizations console's [**Policies** page](https://console.aws.amazon.com/organizations/v2/home/policies) and choose **Service control policies**. **Expected:** the page lists the organization's service control policies, `FullAWSAccess` among them, and offers no button to enable service control policies; note whether `DenyRevokedIdentityCenterUsers` is already listed (it is once it has been deployed in advance, and then step 4 edits it instead of creating it). With the `admin` permission set, never as the user being blocked, the same check from the CLI:

        ```bash
        aws organizations describe-organization --profile rl-mgmt-admin \
          --query Organization.FeatureSet --output text
        aws organizations list-roots --profile rl-mgmt-admin \
          --query "Roots[0].PolicyTypes[?Type=='SERVICE_CONTROL_POLICY'].Status" --output text
        ```

        **Expected:** `ALL`, then `ENABLED`. If the page offers to enable service control policies, or the commands print anything else, do not enable them during the incident, which changes the whole organization: skip step 4, and apply step 5 to the permission sets the user holds in every account, not only the management account (AWS's alternative: "you can also include the Deny policy in the inline policy of permission sets").
    3. **Find the user's ID:** in the [IAM Identity Center console](https://console.aws.amazon.com/singlesignon), **Users**, search for the user by name, expand **General information** and copy the **User ID**. Then choose the user's **AWS accounts** tab, and note each AWS account under **AWS account access** with the permission sets applied in it ([View and change a permission set](https://docs.aws.amazon.com/singlesignon/latest/userguide/howtoviewandchangepermissionset.html)): steps 5 and 6 need them. **Expected:** one user found, whose username is the one the alert names; a **User ID**, copied into the incident record; and at least one account under **AWS account access**, `russetleaf-management` with `break-glass` among them. If no user is found, or the username differs, stop: the alert names another identity, and the steps below would block the wrong user.
    4. **Block the user's sessions in the member accounts:** whether the service control policy is created here, during the incident, or deployed in advance with a placeholder ID and only edited here is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 8; until the operator answers it, both paths stay written below. Step 2 noted which one applies: whether `DenyRevokedIdentityCenterUsers` is already listed on the **Service control policies** page.
        - **When the policy is not listed: create it during the incident** (PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 8). In the [AWS Organizations console](https://console.aws.amazon.com/organizations/v2), open the [**Service control policies**](https://console.aws.amazon.com/organizations/v2/home/policies/service-control-policy) page and choose **Create policy**; enter the **Policy name** `DenyRevokedIdentityCenterUsers`; in the JSON editor, enter the policy below with the user's ID; choose **Create policy**. Then choose the policy's name, and on the **Targets** tab choose **Attach**, choose the radio button next to the organization's root, and choose **Attach policy** ([creating](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_create.html#create-an-scp) and [attaching](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_attach.html) an SCP). **Expected:** the policy's **Targets** tab lists the organization's root ("The list of attached SCPs on the Targets tab is updated to include the new addition"); "The policy change takes effect immediately". AWS "strongly recommends that you don't attach SCPs to the root of your organization without thoroughly testing the impact that the policy has on accounts" ([Service control policies](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html)); this policy matches one user's ID only, and attaching it untested during an incident is the departure decision 8 puts to the operator.
        - **When the policy is listed: edit the policy deployed in advance** (PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 8; its option A deploys the policy below through OpenTofu in `russetleaf-infra/envs/org` with the placeholder ID `Add user ID here`, which matches no user, attached to every OU). In the [AWS Organizations console](https://console.aws.amazon.com/organizations/v2), open the [**Service control policies**](https://console.aws.amazon.com/organizations/v2/home/policies/service-control-policy) page and choose `DenyRevokedIdentityCenterUsers`; on the policy's details page, choose **Edit policy**; in the JSON editor, replace `Add user ID here` with the user's ID and change nothing else; choose **Save changes** ([updating an SCP](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_update.html)). Then open the policy's **Targets** tab. **Expected:** the policy's content shows the user's ID where the placeholder was, and the **Targets** tab lists the OUs it was deployed to. If the **Targets** tab lists no target, attach it as in the path above. Run no apply of `russetleaf-infra/envs/org` until step 9 has put the placeholder back: the code holds the placeholder, so an apply would remove the user's ID and lift the block.

        The policy, in both paths, with the user's ID in place of `<user ID>` (the policy deployed in advance holds `Add user ID here` there):

        ```json
        {
          "Version": "2012-10-17",
          "Statement": [
            {
              "Effect": "Deny",
              "Action": ["*"],
              "Resource": "*",
              "Condition": {
                "StringEquals": { "identitystore:userId": "<user ID>" }
              }
            }
          ]
        }
        ```

    5. **Block the user's sessions in the management account:** add the Deny statement above to the inline policy of each permission set step 3 listed for `russetleaf-management` (`break-glass` among them), as AWS's alternative to an SCP: "you can also include the Deny policy in the inline policy of permission sets and in customer managed policies that are used by the permission sets the user can access" ([Use a Deny policy to revoke active user permissions](https://docs.aws.amazon.com/singlesignon/latest/userguide/prereqs-revoking-user-permissions.html)). The permission sets are managed by OpenTofu in `russetleaf-infra/envs/org`: run no apply of that root module until step 9 has removed the statement again.
        - **In the console** (AWS's [Change a permission set](https://docs.aws.amazon.com/singlesignon/latest/userguide/howtoviewandchangepermissionset.html#howtochangepermissionset)): open the [IAM Identity Center console](https://console.aws.amazon.com/singlesignon/); under **Multi-account permissions**, choose **AWS accounts**; in the tree view, choose `russetleaf-management`; on the account's **Overview** page, under **Assigned Users and Groups**, select the user and choose **Change permission sets**. Make the change to the permission set's inline policy: if it has none, enter the whole policy above; if it has one, add the statement above to its `Statement` list and keep the others (AWS's page says only "Make the desired changes to the permission set"; the screen shows where the inline policy is edited). Choose **Save changes**. Then go to the **Permission sets** tab, select the changed permission set and choose **Update**, and on the **Update permissions** page choose **Update**, which applies the change to the accounts the permission set is assigned in. Where the screen differs, follow the screen and record the difference in this runbook. **Expected:** the permission set's inline policy shows the Deny statement with the user's ID (the confirmation the page shows after **Update** is not documented; the screen is the check).
        - **With the AWS CLI** (only when signed in at step 1 as someone other than the user being blocked, through the `rl-mgmt-admin` profile): AWS's API alternative is `PutInlinePolicyToPermissionSet`, and "If the permission set is already referenced by one or more account assignments, you will need to call `ProvisionPermissionSet` after this action to apply the corresponding IAM policy updates to all assigned accounts" ([put-inline-policy-to-permission-set](https://docs.aws.amazon.com/cli/latest/reference/sso-admin/put-inline-policy-to-permission-set.html); [provision-permission-set](https://docs.aws.amazon.com/cli/latest/reference/sso-admin/provision-permission-set.html)). First the read-only lookup, with the permission set's name in `name` and the user's ID in `user_id`:

            ```bash
            p=rl-mgmt-admin
            name=break-glass
            inst="$(aws sso-admin list-instances --profile "${p}" --query 'Instances[0].InstanceArn' --output text)"
            for arn in $(aws sso-admin list-permission-sets --profile "${p}" --instance-arn "${inst}" \
              --query 'PermissionSets[]' --output text); do
              n="$(aws sso-admin describe-permission-set --profile "${p}" --instance-arn "${inst}" \
                --permission-set-arn "${arn}" --query PermissionSet.Name --output text)"
              [ "${n}" = "${name}" ] && echo "${arn}"
            done
            ```

            **Expected:** one permission set ARN. Then show its current inline policy, with that ARN in `ps`:

            ```bash
            ps='<permission set ARN>'
            aws sso-admin get-inline-policy-for-permission-set --profile "${p}" \
              --instance-arn "${inst}" --permission-set-arn "${ps}" --query InlinePolicy --output text
            ```

            **Expected:** an empty line or `None` when the permission set has no inline policy; otherwise its JSON. Write the policy above, with the user's ID and any statements the current inline policy already has, to a file (`vim /tmp/deny-revoked-user.json`), then set it and provision it:

            ```bash
            aws sso-admin put-inline-policy-to-permission-set --profile "${p}" \
              --instance-arn "${inst}" --permission-set-arn "${ps}" \
              --inline-policy file:///tmp/deny-revoked-user.json
            aws sso-admin provision-permission-set --profile "${p}" \
              --instance-arn "${inst}" --permission-set-arn "${ps}" \
              --target-type ALL_PROVISIONED_ACCOUNTS \
              --query 'PermissionSetProvisioningStatus.[Status,RequestId]' --output text
            ```

            **Expected:** the first command prints nothing; the second prints `IN_PROGRESS` or `SUCCEEDED` with a request ID. Until it shows `SUCCEEDED`, run `aws sso-admin describe-permission-set-provisioning-status --profile "${p}" --instance-arn "${inst}" --provision-permission-set-request-id <request ID> --query 'PermissionSetProvisioningStatus.Status' --output text`. If it shows `FAILED`, read the reason with the same command and `--query 'PermissionSetProvisioningStatus.FailureReason'`, record it in the incident thread, correct what it names (most often the policy file's JSON) and run `put-inline-policy-to-permission-set` and `provision-permission-set` again; if it fails a second time, make the change in the console as above instead, so the block does not wait on the CLI. Repeat for each permission set step 3 listed.
    6. **Remove the user's assignments:** "If access is assigned through group memberships, remove the user from all groups and all direct permission set assignments" ([Revoke user access](https://docs.aws.amazon.com/singlesignon/latest/userguide/revoke-user-permissions.html)).
        - **Each direct assignment** ([Remove user and group access to an AWS account](https://docs.aws.amazon.com/singlesignon/latest/userguide/howtoremoveaccess.html)): in the [IAM Identity Center console](https://console.aws.amazon.com/singlesignon), in the navigation pane, under **Multi-account permissions**, choose **AWS accounts**; in the tree view, choose the name of an account step 3 listed; on its **Overview** page, under **Assigned users and groups**, select the user and choose **Remove access**; in the **Remove access** dialog box, confirm that the name is the user's and choose **Remove access**. Repeat for each account step 3 listed.
        - **Each group membership** ([Remove users from groups](https://docs.aws.amazon.com/singlesignon/latest/userguide/removeusersfromgroups.html)): choose **Groups**, then a group the user belongs to; under **Users in this group**, select the user and choose **Remove users from group**; in the **Remove users** dialog box, choose **Remove users from group**. The project assigns permission sets to the user directly, so normally there is none.

        **Expected:** the user's **AWS accounts** tab lists no account under **AWS account access**. The assignments are managed by OpenTofu in `russetleaf-infra/envs/org`, whose next apply, after the incident, restores the operator's.
    7. **End the access portal session:** in the [IAM Identity Center console](https://console.aws.amazon.com/singlesignon), choose **Users**, then the user's username, then the **Active sessions** tab (the number in parentheses is the count of active sessions). Select the check box next to each session. AWS's two pages name the button differently: [Revoke user access](https://docs.aws.amazon.com/singlesignon/latest/userguide/revoke-user-permissions.html) says **Delete session**, with no dialog, and [View and end active sessions](https://docs.aws.amazon.com/singlesignon/latest/userguide/end-active-sessions.html) says **End sessions**, then, in the dialog box that "confirms you are ending active sessions for this user", type `confirm` and choose **End sessions**. The screen decides: choose the button it shows, and if a dialog asks for `confirm`, type it and choose its **End sessions** (or **Delete session**) button. If a user has many sessions, choose **Load more active sessions** first, since only loaded sessions can be ended. Do this before the next step: "If you disable a user's access before stopping the user session ..., you can no longer stop the user session through the IAM Identity Center console." **Expected:** the user's page again, with a green notification "that the selected sessions were successfully ended", and **Active sessions** showing `(0)`. Ending the portal session does not end the role sessions already issued ("Ending an active session for an IAM Identity Center user doesn't end any active IAM role sessions"), which is what steps 4 and 5 block.
    8. **Disable the user:** choose **Users**, then the user's username; in the **General information** section below the username (expand it if it is collapsed), choose **Disable user access**; in the **Disable user access** dialog box, choose **Disable user access** ([Disable user access](https://docs.aws.amazon.com/singlesignon/latest/userguide/disableuser.html)). **Expected:** the user's page shows its access as disabled, and its details can no longer be edited (AWS: "When you disable user access ... you cannot edit their user details, reset their password, add the user to a group"; the status label the page shows is not documented, so the screen is the check). A sign-in to the AWS access portal as the user is refused from then on.
    9. **Keep the Deny policy for at least 12 hours,** until the role sessions already issued expire: AWS says to "keep the user's user ID in the policy for at least 12 hours". Record the time to remove it in the incident thread. After the 12 hours, sign in as in step 1, then:
        - **Detach and delete the service control policy** (when step 4 created it; once it is deployed in advance, put the placeholder ID back instead, as in the next item; which of the two applies is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 8): in the [AWS Organizations console](https://console.aws.amazon.com/organizations/v2), open the [**Service control policies**](https://console.aws.amazon.com/organizations/v2/home/policies/service-control-policy) page and choose `DenyRevokedIdentityCenterUsers`; on the **Targets** tab, choose the radio button next to the organization's root and choose **Detach**, then **Detach** in the confirmation dialog box; with no target left, choose **Delete** at the top of the page, enter `DenyRevokedIdentityCenterUsers` in the confirmation dialog box, and choose **Delete** ([detaching](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_detach.html) and [deleting](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_delete.html) an SCP). **Expected:** after **Detach**, "The list of attached SCPs is updated" and the **Targets** tab lists nothing; after **Delete**, the **Service control policies** page no longer lists `DenyRevokedIdentityCenterUsers`, while `FullAWSAccess` is still listed. With the AWS CLI instead, first sign the CLI in and check, read-only, which account the profile reaches, by its name (the account's ID is not published). `aws sso login` opens the browser at the AWS access portal, `https://russetleaf.awsapps.com/start`, which asks, in this order, for the IAM Identity Center user's name and its password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch (no PIN); then allow access for the client whose name starts with `botocore-client-`:

            ```bash
            p=rl-mgmt-admin
            aws sso login --profile "${p}"
            aws sts get-caller-identity --profile "${p}" --query Arn --output text | cut -d: -f6
            aws organizations describe-account --profile "${p}" \
              --account-id "$(aws sts get-caller-identity --profile "${p}" --query Account --output text)" \
              --query Account.Name --output text
            ```

            **Expected:** `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`; then `assumed-role/AWSReservedSSO_admin_<suffix>/<session name>`, whose session name is not the user being blocked; then `russetleaf-management`. Any other account name, or the blocked user's session name: stop, and use the console path above. Then detach and delete the policy:

            ```bash
            p=rl-mgmt-admin
            root="$(aws organizations list-roots --profile "${p}" --query 'Roots[0].Id' --output text)"
            scp="$(aws organizations list-policies --profile "${p}" --filter SERVICE_CONTROL_POLICY \
              --query "Policies[?Name=='DenyRevokedIdentityCenterUsers'].Id" --output text)"
            [[ "${root}" =~ ^r- ]] && [[ "${scp}" =~ ^p- ]] &&
              aws organizations detach-policy --profile "${p}" --policy-id "${scp}" --target-id "${root}" &&
              aws organizations delete-policy --profile "${p}" --policy-id "${scp}"
            aws organizations list-policies --profile "${p}" --filter SERVICE_CONTROL_POLICY \
              --query 'Policies[].Name' --output text
            ```

            **Expected:** the detach and the delete print nothing ("This command produces no output"), then the list of SCPs without `DenyRevokedIdentityCenterUsers`.
        - **Put the placeholder ID back in the service control policy** (when it was deployed in advance; PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 8): in the [AWS Organizations console](https://console.aws.amazon.com/organizations/v2), open the [**Service control policies**](https://console.aws.amazon.com/organizations/v2/home/policies/service-control-policy) page and choose `DenyRevokedIdentityCenterUsers`; on the policy's details page, choose **Edit policy**; in the JSON editor, replace the user's ID with `Add user ID here` and change nothing else; choose **Save changes** ([updating an SCP](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_update.html)). **Expected:** the policy's content shows `Add user ID here` again where the user's ID was, and its **Targets** tab still lists the OUs it was deployed to. Then the next plan of `russetleaf-infra/envs/org` shows no change to the policy.
        - **Remove the Deny statement from each permission set's inline policy:** in the console as in step 5 (**Change permission sets**, remove the statement, **Save changes**, then **Update** on the **Permission sets** tab and **Update** on the **Update permissions** page), or with the AWS CLI as in step 5, by `put-inline-policy-to-permission-set` with the earlier statements only, or `aws sso-admin delete-inline-policy-from-permission-set --profile "${p}" --instance-arn "${inst}" --permission-set-arn "${ps}"` when there were none, each followed by `provision-permission-set` until it shows `SUCCEEDED`. **Expected:** `get-inline-policy-for-permission-set` (step 5) prints the earlier inline policy, or an empty line or `None`, with no statement naming the user's ID. Then the next plan of `russetleaf-infra/envs/org` shows no change to the permission sets' inline policies.

    Then follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, when the operator did not start the session.

## Related

[`AwsRootUserActivity.md`](AwsRootUserActivity.md); [`AwsIamPolicyChanged.md`](AwsIamPolicyChanged.md).
