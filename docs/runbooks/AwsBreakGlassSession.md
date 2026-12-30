# Runbook: AwsBreakGlassSession

- **Alert:** `AwsBreakGlassSession`
- **Severity:** warning
- **Components:** IAM Identity Center, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; the step 2.1b spec, decision 8

## Summary

A session of the break-glass permission set's role started (`AssumeRoleWithSAML` for a role named `AWSReservedSSO_break-glass_<id>`), in the console or the CLI. Step 2.1b's EventBridge alert covers the break-glass console sign-ins; this alert covers every session, the CLI ones included.

## Symptoms

`AwsBreakGlassSession` in `#rl-security`, naming the user, the account and the source address.

## Impact

Full administrator access to the account: **SEV1** unless the operator started it for a recorded test or an incident.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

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
- **Unexplained** (risk medium, reversible): the role `AWSReservedSSO_break-glass_<id>` is one IAM Identity Center owns, so its sessions are not revoked in the IAM console; AWS's procedure blocks the user's active role sessions with a Deny policy on the user's ID, then ends the user's access in IAM Identity Center ([Revoke user access](https://docs.aws.amazon.com/singlesignon/latest/userguide/revoke-user-permissions.html); [Use a Deny policy to revoke active user permissions](https://docs.aws.amazon.com/singlesignon/latest/userguide/prereqs-revoking-user-permissions.html)). The Deny policy reaches the member accounts as a service control policy (step 4), and the management account through the inline policy of each permission set the user holds there (step 5), since "SCPs don't affect users or roles in the management account" ([Service control policies](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html)). Whether the service control policy is deployed in advance with a placeholder ID, as AWS recommends, is a decision pending the operator (the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 8); until it is answered, step 4 creates it during the incident. In the management account, in this order:
    1. **Sign in as someone other than the user being blocked:** the Deny policy matches the user's ID, so a responder signed in as that user loses their own session at step 4 or 5.
        - **When the alert names another user:** open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (the portal asks for the user's name, then its password, both from that item, then a YubiKey touch), expand `russetleaf-management` and choose the `admin` permission set's console link ([AWS management account setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/aws-management-account/), Part 6, step 1).
        - **When the alert names the operator's own IAM Identity Center user** (the directory holds only that user, so a stolen break-glass credential is that user's): sign in as the management account's root user instead. Open `https://console.aws.amazon.com/`, choose **Root user**, enter the **Username** of the Bitwarden item `AWS russetleaf-management - root login` under **Root user email address**, choose **Next**, enter the item's **Password** and choose **Sign in**, then touch the YubiKey the browser asks for (`yubikey-primary` or `yubikey-backup`) ([AWS management account setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/aws-management-account/), Part 1, step 7). Root has no access keys, so this responder follows the console paths below, never the AWS CLI alternatives, which sign in through the user being blocked.

        **Expected:** the account menu at the top right shows `russetleaf-management`, with the `admin` role or the root user. If it shows another account or the user being blocked, sign out and sign in again as above.
    2. **Check the prerequisites (read-only):** service control policies "are available only in an organization that has all features enabled", and a policy type must be enabled before a policy of that type can be created ([Service control policies](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html); [Enabling a policy type](https://docs.aws.amazon.com/organizations/latest/userguide/enable-policy-type.html)). Open the AWS Organizations console's [**Policies** page](https://console.aws.amazon.com/organizations/v2/home/policies) and choose **Service control policies**. **Expected:** the page lists the organization's service control policies, `FullAWSAccess` among them, and offers no button to enable service control policies; note whether `DenyRevokedIdentityCenterUsers` is already listed (it is once it has been deployed in advance, and then step 4 edits it instead of creating it). With the `admin` permission set, never as the user being blocked, the same check from the CLI:

        ```bash
        aws organizations describe-organization --profile rl-mgmt-admin \
          --query Organization.FeatureSet --output text
        aws organizations list-roots --profile rl-mgmt-admin \
          --query "Roots[0].PolicyTypes[?Type=='SERVICE_CONTROL_POLICY'].Status" --output text
        ```

        **Expected:** `ALL`, then `ENABLED`. If the page offers to enable service control policies, or the commands print anything else, do not enable them during the incident, which changes the whole organization: skip step 4, and apply step 5 to the permission sets the user holds in every account, not only the management account (AWS's alternative: "you can also include the Deny policy in the inline policy of permission sets").
    3. **Find the user's ID:** in the [IAM Identity Center console](https://console.aws.amazon.com/singlesignon), **Users**, search for the user by name, expand **General information** and copy the **User ID**. Then choose the user's **AWS accounts** tab, and note each AWS account under **AWS account access** with the permission sets applied in it ([View and change a permission set](https://docs.aws.amazon.com/singlesignon/latest/userguide/howtoviewandchangepermissionset.html)): steps 5 and 6 need them.
    4. **Block the user's sessions in the member accounts:** in the [AWS Organizations console](https://console.aws.amazon.com/organizations/v2), on the **Service control policies** page, choose **Create policy**; enter the **Policy name** `DenyRevokedIdentityCenterUsers`; in the JSON editor, enter the policy below with the user's ID; choose **Create policy**. Then choose the policy's name, and on the **Targets** tab choose **Attach**, choose the radio button next to the organization's root, and choose **Attach policy** ([creating](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_create.html#create-an-scp) and [attaching](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_attach.html) an SCP). **Expected:** the policy is listed on the **Targets** tab; "The policy change takes effect immediately". AWS "strongly recommends that you don't attach SCPs to the root of your organization without thoroughly testing the impact that the policy has on accounts" ([Service control policies](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html)); this policy matches one user's ID only, and attaching it untested during an incident is the departure decision 8 puts to the operator.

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
        - **In the console:** AWS documents no click path for editing a permission set's inline policy; the nearest documented procedure is [Change a permission set](https://docs.aws.amazon.com/singlesignon/latest/userguide/howtoviewandchangepermissionset.html#howtochangepermissionset), whose actions are used here, and where the screen differs, follow the screen and record the difference in this runbook. In the [IAM Identity Center console](https://console.aws.amazon.com/singlesignon/), under **Multi-account permissions**, choose **Permission sets**, and choose the permission set. On its page, find the inline policy (the page does not document where; look for an inline policy section and its edit button) and edit it: if it has no inline policy, enter the whole policy above; if it has one, add the statement above to its `Statement` list and keep the others. Choose **Save changes**. Then, on the **Permission sets** tab, select the changed permission set and choose **Update**, and on the **Update permissions** page choose **Update**, which applies the change to the accounts the permission set is assigned in. **Expected:** the permission set's inline policy shows the Deny statement with the user's ID (the confirmation the page shows after **Update** is not documented; the screen is the check).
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

            **Expected:** the first command prints nothing; the second prints `IN_PROGRESS` or `SUCCEEDED` with a request ID. Until it shows `SUCCEEDED`, run `aws sso-admin describe-permission-set-provisioning-status --profile "${p}" --instance-arn "${inst}" --provision-permission-set-request-id <request ID> --query 'PermissionSetProvisioningStatus.Status' --output text`. Repeat for each permission set step 3 listed.
    6. **Remove the user's assignments:** "If access is assigned through group memberships, remove the user from all groups and all direct permission set assignments" ([Revoke user access](https://docs.aws.amazon.com/singlesignon/latest/userguide/revoke-user-permissions.html)).
        - **Each direct assignment** ([Remove user and group access to an AWS account](https://docs.aws.amazon.com/singlesignon/latest/userguide/howtoremoveaccess.html)): in the [IAM Identity Center console](https://console.aws.amazon.com/singlesignon), in the navigation pane, under **Multi-account permissions**, choose **AWS accounts**; in the tree view, choose the name of an account step 3 listed; on its **Overview** page, under **Assigned users and groups**, select the user and choose **Remove access**; in the **Remove access** dialog box, confirm that the name is the user's and choose **Remove access**. Repeat for each account step 3 listed.
        - **Each group membership** ([Remove users from groups](https://docs.aws.amazon.com/singlesignon/latest/userguide/removeusersfromgroups.html)): choose **Groups**, then a group the user belongs to; under **Users in this group**, select the user and choose **Remove users from group**; in the **Remove users** dialog box, choose **Remove users from group**. The project assigns permission sets to the user directly, so normally there is none.

        **Expected:** the user's **AWS accounts** tab lists no account under **AWS account access**. The assignments are managed by OpenTofu in `russetleaf-infra/envs/org`, whose next apply, after the incident, restores the operator's.
    7. **End the access portal session:** in the IAM Identity Center console, **Users**, the user, the **Active sessions** tab; select the check boxes next to the sessions and choose **Delete session**. Do this before the next step: once the user is disabled, the console can no longer stop the session.
    8. **Disable the user:** **Users**, the user, expand **General information** and choose **Disable user access**.
    9. **Keep the Deny policy for at least 12 hours,** until the role sessions already issued expire: AWS says to "keep the user's user ID in the policy for at least 12 hours". Then detach and delete the service control policy (or, once it is deployed in advance, put the placeholder ID back), and remove the Deny statement from each permission set's inline policy, in the console as in step 5 (**Save changes**, then **Update** and **Update**), or with the AWS CLI by `put-inline-policy-to-permission-set` with the earlier statements only, or `delete-inline-policy-from-permission-set` when there were none, each followed by `provision-permission-set` as in step 5.

    Then follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, when the operator did not start the session.

## Related

[`AwsRootUserActivity.md`](AwsRootUserActivity.md); [`AwsIamPolicyChanged.md`](AwsIamPolicyChanged.md).
