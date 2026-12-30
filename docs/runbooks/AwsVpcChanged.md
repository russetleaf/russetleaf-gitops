# Runbook: AwsVpcChanged

- **Alert:** `AwsVpcChanged`
- **Severity:** warning
- **Components:** VPCs and peering connections, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.14

## Summary

A VPC was created, changed or deleted, a VPC peering connection was requested, accepted, rejected or deleted, or a VPC's ClassicLink changed. VPCs change through OpenTofu; any other change may join a VPC to another account's network.

## Symptoms

`AwsVpcChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible path to or from another network: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

1. **The change:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*Vpc.*" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; for a peering connection, `detail_requestParameters_peerOwnerId` is one of the organization's accounts.

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker peering a VPC with an outside account.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, a command): no root module manages a VPC or a peering connection in Phase 1 (`git -C ~/GitHub/russetleaf-infra grep -lE 'resource "aws_(default_)?vpc' -- envs/` finds none; the default VPCs were deleted in step 2.0), so an apply restores nothing: remove what the change made, with the IDs from check 1. Sign the CLI in with `aws sso login --sso-session russetleaf` (the AWS access portal asks for the IAM Identity Center user's name and password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch; then allow the client whose name starts with `botocore-client-`). Each block sets the alert's account's `admin` and `read-only` profiles (russetleaf-onprem's shown; `rl-<account code>-admin` and `rl-<account code>-readonly` otherwise) and its Region at the top. First, which account the profile reaches, by its name:

    ```bash
    p=rl-onprem-admin
    r=us-east-1
    aws sts get-caller-identity --profile "${p}" --query Arn --output text | cut -d: -f6
    aws organizations describe-account --profile rl-mgmt-readonly \
      --account-id "$(aws sts get-caller-identity --profile "${p}" --query Account --output text)" \
      --query Account.Name --output text
    ```

    **Expected:** `assumed-role/AWSReservedSSO_admin_<suffix>/<session name>`, then the alert's account by its name, `russetleaf-onprem` here (any other name: stop, and set `p` and `ro` in the blocks below to that account's profiles).

    **A peering connection:** first the connection, its peer and the routes that send traffic over it (read-only):

    ```bash
    ro=rl-onprem-readonly
    r=us-east-1
    pcx='<pcx- ID>'
    aws ec2 describe-vpc-peering-connections --profile "${ro}" --region "${r}" --vpc-peering-connection-ids "${pcx}" \
      --query 'VpcPeeringConnections[].[Status.Code,RequesterVpcInfo.VpcId,RequesterVpcInfo.OwnerId,AccepterVpcInfo.VpcId,AccepterVpcInfo.OwnerId,AccepterVpcInfo.Region]' --output text
    aws organizations list-accounts --profile rl-mgmt-readonly --query 'Accounts[].[Id,Name]' --output text
    aws ec2 describe-route-tables --profile "${ro}" --region "${r}" \
      --filters Name=route.vpc-peering-connection-id,Values="${pcx}" \
      --query "RouteTables[].[RouteTableId,Routes[?VpcPeeringConnectionId=='${pcx}'].DestinationCidrBlock]" --output text
    ```

    **Expected:** the connection's status (`pending-acceptance` or `active`), each side's VPC, account and Region; then the organization's accounts, against which both owner IDs are compared: a peer account not in the list is an outside network, which makes the incident SEV1 and is recorded in the incident thread (the IDs stay out of anything published); then each route table with the destinations it sends over the connection. Then delete the connection and those routes, which would otherwise be left pointing at nothing (the state `blackhole`):

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    pcx='<pcx- ID>'
    aws ec2 delete-vpc-peering-connection --profile "${p}" --region "${r}" \
      --vpc-peering-connection-id "${pcx}" --query Return --output text
    aws ec2 delete-route --profile "${p}" --region "${r}" \
      --route-table-id <route table ID> --destination-cidr-block <destination CIDR>
    aws ec2 describe-vpc-peering-connections --profile "${ro}" --region "${r}" \
      --vpc-peering-connection-ids "${pcx}" --query 'VpcPeeringConnections[].Status.Code' --output text
    ```

    Repeat the `delete-route` line for each route listed. **Expected:** `True`, nothing from each `delete-route`, then `deleted` (or `deleting`).

    **A VPC created by hand:** AWS deletes a VPC only once its subnets, internet gateways, security groups other than the default, route tables other than the main one and network ACLs other than the default are gone; the default ones go with the VPC (AWS's [VPC deletion procedure for the command line](https://docs.aws.amazon.com/vpc/latest/userguide/delete-vpc.html#delete-vpc-cli)). First what it holds (read-only):

    ```bash
    ro=rl-onprem-readonly
    r=us-east-1
    vpc='<VPC ID>'
    aws ec2 describe-vpcs --profile "${ro}" --region "${r}" --vpc-ids "${vpc}" --query 'Vpcs[].[CidrBlock,IsDefault,State]' --output text
    aws ec2 describe-network-interfaces --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'NetworkInterfaces[].[NetworkInterfaceId,InterfaceType,Description]' --output text
    aws ec2 describe-subnets --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'Subnets[].SubnetId' --output text
    aws ec2 describe-internet-gateways --profile "${ro}" --region "${r}" --filters Name=attachment.vpc-id,Values="${vpc}" \
      --query 'InternetGateways[].InternetGatewayId' --output text
    aws ec2 describe-security-groups --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query "SecurityGroups[?GroupName!='default'].GroupId" --output text
    aws ec2 describe-route-tables --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'RouteTables[?length(Associations[?Main]) == `0`].RouteTableId' --output text
    aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'NetworkAcls[?!IsDefault].NetworkAclId' --output text
    ```

    **Expected:** the VPC's range, `False` and `available`; then **no network interface**: one means something runs in the VPC (an instance, an endpoint, a load balancer), which is evidence: stop, record it and bring it to the operator before deleting anything; then the subnets, internet gateways, security groups, route tables and network ACLs to delete, each line empty when there are none. Then delete them in that order, and the VPC:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    vpc='<VPC ID>'
    for s in $(aws ec2 describe-subnets --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'Subnets[].SubnetId' --output text); do
      aws ec2 delete-subnet --profile "${p}" --region "${r}" --subnet-id "${s}" && echo "deleted ${s}"
    done
    for g in $(aws ec2 describe-internet-gateways --profile "${ro}" --region "${r}" --filters Name=attachment.vpc-id,Values="${vpc}" \
      --query 'InternetGateways[].InternetGatewayId' --output text); do
      aws ec2 detach-internet-gateway --profile "${p}" --region "${r}" --internet-gateway-id "${g}" --vpc-id "${vpc}" &&
        aws ec2 delete-internet-gateway --profile "${p}" --region "${r}" --internet-gateway-id "${g}" && echo "deleted ${g}"
    done
    for sg in $(aws ec2 describe-security-groups --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query "SecurityGroups[?GroupName!='default'].GroupId" --output text); do
      aws ec2 delete-security-group --profile "${p}" --region "${r}" --group-id "${sg}" >/dev/null && echo "deleted ${sg}"
    done
    for t in $(aws ec2 describe-route-tables --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'RouteTables[?length(Associations[?Main]) == `0`].RouteTableId' --output text); do
      aws ec2 delete-route-table --profile "${p}" --region "${r}" --route-table-id "${t}" && echo "deleted ${t}"
    done
    for a in $(aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'NetworkAcls[?!IsDefault].NetworkAclId' --output text); do
      aws ec2 delete-network-acl --profile "${p}" --region "${r}" --network-acl-id "${a}" && echo "deleted ${a}"
    done
    aws ec2 delete-vpc --profile "${p}" --region "${r}" --vpc-id "${vpc}" && echo "deleted ${vpc}"
    aws ec2 describe-vpcs --profile "${ro}" --region "${r}" --vpc-ids "${vpc}"
    ```

    **Expected:** a `deleted subnet-...` line for each subnet, `deleted igw-...` for each internet gateway, `deleted sg-...` for each security group, `deleted rtb-...` for each route table and `deleted acl-...` for each network ACL the checks listed; then `deleted vpc-...`; then `InvalidVpcID.NotFound`. A `DependencyViolation` names what still holds the resource: a security group that another group's rule refers to goes once that rule is revoked (`aws ec2 revoke-security-group-ingress --profile "${p}" --region "${r}" --group-id <referring group ID> --security-group-rule-ids <rule ID>`, which prints `True` with `--query Return --output text`), and an internet gateway with a public address still mapped is brought to the operator; then run the block again.

    **A default VPC created again by hand** (`CreateDefaultVpc`): delete it with the project's script from the `russetleaf-infra` clone, which deletes its subnets, then detaches and deletes its internet gateway, then deletes the VPC, and leaves alone a default VPC with a network interface (exit code `65`). First its dry run, which only reports:

    ```bash
    p=rl-onprem-admin
    r=us-east-1
    (cd ~/GitHub/russetleaf-infra && scripts/aws/delete-default-vpcs.sh --profile "${p}" --region "${r}")
    ```

    **Expected:** `==> rl-onprem-admin in us-east-1`, then `Would delete vpc-<ID>: 1 internet gateway(s) igw-<ID>, <n> subnet(s) subnet-<ID> ...`, the VPC check 1 names. Then the delete:

    ```bash
    p=rl-onprem-admin
    r=us-east-1
    (cd ~/GitHub/russetleaf-infra && scripts/aws/delete-default-vpcs.sh --apply --profile "${p}" --region "${r}"); echo "exit $?"
    ```

    **Expected:** `==> rl-onprem-admin in us-east-1`, then `Deleted vpc-<ID>, 1 internet gateway(s) and <n> subnet(s).` and `exit 0`. `exit 65`, with `has <n> network interface(s)`, means something uses it: stop and bring it to the operator. Once a root module manages the VPC (Phase 3), plan and apply it instead.
- **Unexplained:** delete the peering connection or undo the change first (above), then revoke the identity that made it, and follow [`incident-response.md`](incident-response.md). Find the identity's type in check 1's event, the field `detail_userIdentity_type` (its ARN in `detail_userIdentity_arn`), and sign in to the identity's account with the `admin` permission set: open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), expand the account and choose the `admin` permission set's console link. **Expected:** the account menu at the top right shows that account and `admin`. Then, by the identity's type (risk medium, reversible: a key activated again, the inline policy removed, console access enabled again):
    - **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
    - **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): in the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    - **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
    - **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user):** block the user in the management account with the nine steps of the "Unexplained" fix in [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md): the Deny policy on the user's ID, as a service control policy and in the permission sets' inline policies; the removal of the user's assignments; the end of the portal session; and the disabled user. They are the set's longest procedure, kept in that one runbook, and a hand-off copies them from there in full.
    - **`Root`:** the six steps of the "Unexplained" fix in [`AwsRootUserActivity.md`](AwsRootUserActivity.md), for the management account's root user.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsRouteTableChanged.md`](AwsRouteTableChanged.md); [`AwsVpcBlockPublicAccessChanged.md`](AwsVpcBlockPublicAccessChanged.md).
