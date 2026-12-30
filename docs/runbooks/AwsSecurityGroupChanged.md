# Runbook: AwsSecurityGroupChanged

- **Alert:** `AwsSecurityGroupChanged`
- **Severity:** warning
- **Components:** EC2 security groups, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.10

## Summary

A security group, or one of its ingress or egress rules, was created, changed or deleted. Security groups change through OpenTofu; any other change may open a port to the internet or between networks the design keeps apart.

## Symptoms

`AwsSecurityGroupChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible new path into a resource: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change, with the rules it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*SecurityGroup.*" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters_groupId` names the group, and `detail_requestParameters` the rule.
2. **Security Hub:** signed in to `russetleaf-security-tooling`, Security Hub's delegated administrator, with `read-only`, open the [Security Hub CSPM console](https://console.aws.amazon.com/securityhub/) in `us-east-1`, choose **Controls** in the navigation pane, and for each of `EC2.2`, `EC2.18` and `EC2.19`, search for the control, choose it, and find the finding for the group's ID. **Expected:** **Passed** for each (a new finding can take up to a day after the change; the screen's labels decide).

## Likely causes

- An OpenTofu apply.
- A service that manages its own security groups (an EKS cluster in Phase 3).
- A hand change during debugging.
- An attacker opening a path.

## Fixes

- **An apply, or a service's own change:** none (risk none).
- **A hand change** (risk low, reversible, a command): no root module manages a security group in Phase 1 (`git -C ~/GitHub/russetleaf-infra grep -l aws_security_group -- envs/` finds none), so an apply restores nothing: remove what the change added, with the IDs from check 1. Sign the CLI in with `aws sso login --sso-session russetleaf` (the AWS access portal asks for the IAM Identity Center user's name and password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch; then allow the client whose name starts with `botocore-client-`). Each block sets the alert's account's `admin` and `read-only` profiles (russetleaf-onprem's shown; `rl-<account code>-admin` and `rl-<account code>-readonly` otherwise), its Region and the group's ID at the top. First the read-only checks: which account the profile reaches, by its name, then the group, its rules, the network interfaces that use it and the groups whose rules refer to it:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    sg='<group ID>'
    aws sts get-caller-identity --profile "${p}" --query Arn --output text | cut -d: -f6
    aws organizations describe-account --profile rl-mgmt-readonly \
      --account-id "$(aws sts get-caller-identity --profile "${p}" --query Account --output text)" \
      --query Account.Name --output text
    aws ec2 describe-security-groups --profile "${ro}" --region "${r}" --group-ids "${sg}" \
      --query 'SecurityGroups[].[GroupName,VpcId,Description]' --output text
    aws ec2 describe-security-group-rules --profile "${ro}" --region "${r}" \
      --filters Name=group-id,Values="${sg}" \
      --query 'SecurityGroupRules[].[SecurityGroupRuleId,IsEgress,IpProtocol,FromPort,ToPort,CidrIpv4]' --output text
    aws ec2 describe-network-interfaces --profile "${ro}" --region "${r}" --filters Name=group-id,Values="${sg}" \
      --query 'NetworkInterfaces[].[NetworkInterfaceId,InterfaceType,Description]' --output text
    aws ec2 describe-security-groups --profile "${ro}" --region "${r}" --filters Name=ip-permission.group-id,Values="${sg}" \
      --query 'SecurityGroups[].GroupId' --output text
    ```

    **Expected:** `assumed-role/AWSReservedSSO_admin_<suffix>/<session name>`; then the alert's account by its name, `russetleaf-onprem` here (any other name: stop, and set `p` and `ro` to that account's profiles); then the group's name, VPC and description; its rules, each with its `sgr-` ID, the one the call added among them (also in the call's `detail_responseElements`); the network interfaces using the group (none for a group nothing uses; a group an AWS service manages, an EKS cluster's from Phase 3, is left to that service); and the groups whose inbound rules refer to it (none, usually). Then, by what the call did:
    - **A rule added** (`AuthorizeSecurityGroupIngress`, `AuthorizeSecurityGroupEgress`): revoke it by its rule ID:

        ```bash
        p=rl-onprem-admin
        ro=rl-onprem-readonly
        r=us-east-1
        sg='<group ID>'
        aws ec2 revoke-security-group-ingress --profile "${p}" --region "${r}" \
          --group-id "${sg}" --security-group-rule-ids <rule ID> --query Return --output text
        aws ec2 describe-security-group-rules --profile "${ro}" --region "${r}" \
          --filters Name=group-id,Values="${sg}" \
          --query 'SecurityGroupRules[].[SecurityGroupRuleId,IsEgress,IpProtocol,FromPort,ToPort,CidrIpv4]' --output text
        ```

        Use `revoke-security-group-egress` for an outbound rule (`IsEgress` `True`). **Expected:** `True`, then the group's rules without that rule ID.
    - **A group created by hand** (`CreateSecurityGroup`): AWS refuses to delete a group a network interface uses or another group's rule refers to. A network interface listed above is something running, which is evidence: stop and bring it to the operator. For each referring group listed, revoke its rule that names this group (its `sgr-` ID from `describe-security-group-rules` with that group's ID, then `revoke-security-group-ingress` as above with that group's ID). Then delete the group:

        ```bash
        p=rl-onprem-admin
        ro=rl-onprem-readonly
        r=us-east-1
        sg='<group ID>'
        aws ec2 delete-security-group --profile "${p}" --region "${r}" --group-id "${sg}" >/dev/null && echo "deleted ${sg}"
        aws ec2 describe-security-groups --profile "${ro}" --region "${r}" --group-ids "${sg}"
        ```

        **Expected:** `deleted sg-...`, then `InvalidGroup.NotFound`.

    Once a root module manages the VPC (Phase 3), plan and apply it instead.
- **Unexplained:** remove the rule first (above), then revoke the identity that made the change, and follow [`incident-response.md`](incident-response.md). Find the identity's type in check 1's event, the field `detail_userIdentity_type` (its ARN in `detail_userIdentity_arn`), and sign in to the identity's account with the `admin` permission set: open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), expand the account and choose the `admin` permission set's console link. **Expected:** the account menu at the top right shows that account and `admin`. Then, by the identity's type (risk medium, reversible: a key activated again, the inline policy removed, console access enabled again):
    - **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
    - **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): in the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    - **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
    - **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user):** block the user in the management account with the nine steps of the "Unexplained" fix in [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md): the Deny policy on the user's ID, as a service control policy and in the permission sets' inline policies; the removal of the user's assignments; the end of the portal session; and the disabled user. They are the set's longest procedure, kept in that one runbook, and a hand-off copies them from there in full.
    - **`Root`:** the six steps of the "Unexplained" fix in [`AwsRootUserActivity.md`](AwsRootUserActivity.md), for the management account's root user.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply or service explains the change.

## Related

[`AwsNetworkAclChanged.md`](AwsNetworkAclChanged.md); [`AwsVpcBlockPublicAccessChanged.md`](AwsVpcBlockPublicAccessChanged.md).
