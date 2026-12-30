# Runbook: AwsNetworkAclChanged

- **Alert:** `AwsNetworkAclChanged`
- **Severity:** warning
- **Components:** VPC network ACLs, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.11

## Summary

A network ACL, one of its entries or a subnet's association was created, replaced or deleted. Network ACLs change through OpenTofu; any other change may open a subnet to traffic the design refuses.

## Symptoms

`AwsNetworkAclChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible new path into a subnet: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change, with the entry it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*NetworkAcl.*" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters_networkAclId` names the ACL.
2. **Security Hub:** signed in to `russetleaf-security-tooling`, Security Hub's delegated administrator, with `read-only`, open the [Security Hub CSPM console](https://console.aws.amazon.com/securityhub/) in `us-east-1`, choose **Controls** in the navigation pane, search for `EC2.21`, choose it, and find the finding for the ACL's ID. **Expected:** **Passed** (a new finding can take up to a day after the change; the screen's labels decide).

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker opening a path.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, commands): no root module manages a network ACL in Phase 1 (`git -C ~/GitHub/russetleaf-infra grep -l aws_network_acl -- envs/` finds none), so an apply restores nothing: undo the call with the AWS CLI, with the IDs from check 1. Sign the CLI in with `aws sso login --sso-session russetleaf` (the AWS access portal asks for the IAM Identity Center user's name and password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch; then allow the client whose name starts with `botocore-client-`). Each block sets the alert's account's `admin` and `read-only` profiles (russetleaf-onprem's shown; `rl-<account code>-admin` and `rl-<account code>-readonly` otherwise), its Region and the ACL's ID at the top. First the read-only checks: which account the profile reaches, by its name, then the ACL, its entries and its subnet associations:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    acl='<ACL ID>'
    aws sts get-caller-identity --profile "${p}" --query Arn --output text | cut -d: -f6
    aws organizations describe-account --profile rl-mgmt-readonly \
      --account-id "$(aws sts get-caller-identity --profile "${p}" --query Account --output text)" \
      --query Account.Name --output text
    aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --network-acl-ids "${acl}" \
      --query 'NetworkAcls[].[VpcId,IsDefault]' --output text
    aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --network-acl-ids "${acl}" \
      --query 'NetworkAcls[].Entries[].[RuleNumber,Egress,Protocol,RuleAction,CidrBlock,PortRange.From,PortRange.To]' --output text
    aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --network-acl-ids "${acl}" \
      --query 'NetworkAcls[].Associations[].[NetworkAclAssociationId,SubnetId]' --output text
    ```

    **Expected:** `assumed-role/AWSReservedSSO_admin_<suffix>/<session name>`; then the alert's account by its name, `russetleaf-onprem` here (any other name: stop, and set `p` and `ro` to that account's profiles); then the ACL's VPC with `False` for an ACL created by hand (`True` for a VPC's default ACL); its entries, the one the call wrote among them; and the subnets associated with it, each with its `aclassoc-` ID. Then, by the call check 1 shows:
    - **`CreateNetworkAclEntry`** (an entry added): delete it, with the rule number and direction from `detail_requestParameters` (`egress` `false` is inbound):

        ```bash
        p=rl-onprem-admin
        ro=rl-onprem-readonly
        r=us-east-1
        acl='<ACL ID>'
        aws ec2 delete-network-acl-entry --profile "${p}" --region "${r}" \
          --network-acl-id "${acl}" --rule-number <rule number> --ingress
        aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --network-acl-ids "${acl}" \
          --query 'NetworkAcls[].Entries[].[RuleNumber,Egress,Protocol,RuleAction,CidrBlock,PortRange.From,PortRange.To]' --output text
        ```

        Use `--egress` instead of `--ingress` for an outbound entry. **Expected:** nothing from the delete, then the ACL's entries without that rule number in that direction.
    - **`ReplaceNetworkAclEntry`** (an entry changed): put the entry back as it was, never delete it, since the entry existed before the call. Its earlier values are in AWS Config's history of the ACL:

        ```bash
        ro=rl-onprem-readonly
        r=us-east-1
        acl='<ACL ID>'
        aws configservice get-resource-config-history --profile "${ro}" --region "${r}" \
          --resource-type AWS::EC2::NetworkAcl --resource-id "${acl}" --limit 2 \
          --query 'configurationItems[].[configurationItemCaptureTime,configuration]' --output text
        ```

        **Expected:** two configuration items, the newest first; the second, captured before the call, lists in its `entries` the rule as it was: its `ruleNumber`, `egress`, `protocol`, `ruleAction`, `cidrBlock` and, for TCP or UDP, `portRange`. If only one item is listed (Config had not recorded the ACL before the call), find the rule's earlier values in its previous `CreateNetworkAclEntry` or `ReplaceNetworkAclEntry` event, with check 1's query over a longer time range. Then replace the entry with those values:

        ```bash
        p=rl-onprem-admin
        ro=rl-onprem-readonly
        r=us-east-1
        acl='<ACL ID>'
        aws ec2 replace-network-acl-entry --profile "${p}" --region "${r}" --network-acl-id "${acl}" \
          --rule-number <rule number> --ingress --protocol <protocol number> --rule-action <allow or deny> \
          --cidr-block <earlier CIDR> --port-range From=<from>,To=<to>
        aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --network-acl-ids "${acl}" \
          --query 'NetworkAcls[].Entries[].[RuleNumber,Egress,Protocol,RuleAction,CidrBlock,PortRange.From,PortRange.To]' --output text
        ```

        Use `--egress` instead of `--ingress` for an outbound entry, and leave out `--port-range` when the protocol is `-1` (all). **Expected:** nothing from the replace, then the entry with its earlier values.
    - **`ReplaceNetworkAclAssociation`** (a subnet moved to another ACL): move the subnet back to the ACL it had, the VPC's default ACL unless check 1's earlier events show it moved from another. First the default ACL's ID, with the VPC from the first block:

        ```bash
        ro=rl-onprem-readonly
        r=us-east-1
        aws ec2 describe-network-acls --profile "${ro}" --region "${r}" \
          --filters Name=vpc-id,Values=<VPC ID> Name=default,Values=true \
          --query 'NetworkAcls[].NetworkAclId' --output text
        ```

        **Expected:** one `acl-` ID. Then replace the association, with the subnet's `aclassoc-` ID from the first block:

        ```bash
        p=rl-onprem-admin
        ro=rl-onprem-readonly
        r=us-east-1
        aws ec2 replace-network-acl-association --profile "${p}" --region "${r}" \
          --association-id <aclassoc- ID> --network-acl-id <earlier ACL ID> --query NewAssociationId --output text
        aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --network-acl-ids <earlier ACL ID> \
          --query 'NetworkAcls[].Associations[].[NetworkAclAssociationId,SubnetId]' --output text
        ```

        **Expected:** a new `aclassoc-` ID, then the earlier ACL's associations with the subnet among them.
    - **`CreateNetworkAcl`** (an ACL created): AWS refuses to delete an ACL a subnet is associated with, so first move each subnet the first block listed back to the VPC's default ACL (the item above), until the association query on the ACL prints nothing; then delete it:

        ```bash
        p=rl-onprem-admin
        ro=rl-onprem-readonly
        r=us-east-1
        acl='<ACL ID>'
        aws ec2 delete-network-acl --profile "${p}" --region "${r}" --network-acl-id "${acl}"
        aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --network-acl-ids "${acl}"
        ```

        **Expected:** nothing from the delete, then `InvalidNetworkAclID.NotFound`.
    - **`DeleteNetworkAclEntry`, `DeleteNetworkAcl`:** in Phase 1 no code holds a network ACL, so nothing the design needs was removed and nothing is restored; record the deletion in the incident thread.

    Once a root module manages the VPC (Phase 3), plan and apply it instead.
- **Unexplained:** undo the change first (the commands above), then revoke the identity that made it, and follow [`incident-response.md`](incident-response.md). Find the identity's type in check 1's event, the field `detail_userIdentity_type` (its ARN in `detail_userIdentity_arn`), and sign in to the identity's account with the `admin` permission set: open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), expand the account and choose the `admin` permission set's console link. **Expected:** the account menu at the top right shows that account and `admin`. Then, by the identity's type (risk medium, reversible: a key activated again, the inline policy removed, console access enabled again):
    - **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
    - **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): in the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    - **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
    - **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user):** block the user in the management account with the nine steps of the "Unexplained" fix in [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md): the Deny policy on the user's ID, as a service control policy and in the permission sets' inline policies; the removal of the user's assignments; the end of the portal session; and the disabled user. They are the set's longest procedure, kept in that one runbook, and a hand-off copies them from there in full.
    - **`Root`:** the six steps of the "Unexplained" fix in [`AwsRootUserActivity.md`](AwsRootUserActivity.md), for the management account's root user.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsSecurityGroupChanged.md`](AwsSecurityGroupChanged.md); [`AwsRouteTableChanged.md`](AwsRouteTableChanged.md).
