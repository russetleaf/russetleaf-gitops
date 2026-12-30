# Runbook: AwsRouteTableChanged

- **Alert:** `AwsRouteTableChanged`
- **Severity:** warning
- **Components:** VPC route tables, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.13

## Summary

A route or a route table was created, replaced, disassociated or deleted. Routes change through OpenTofu; any other change may send a subnet's traffic around the network's controls, for example straight to an internet gateway.

## Symptoms

`AwsRouteTableChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible new path for a subnet's traffic: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

1. **The change, with the route it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*Route.*" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters_routeTableId` names the table and `detail_requestParameters_destinationCidrBlock` the route.
2. **OpenTofu's view:** no root module manages a route table in Phase 1 (`git -C ~/GitHub/russetleaf-infra grep -lE 'resource "aws_route(_table)?"' -- envs/` finds none), so in Phase 1 no apply explains a route change. Once a root module manages the VPC (Phase 3), its plan, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out (steps 1 to 5), shows `No changes.` if an apply made the change. **Expected:** in Phase 1, the search prints nothing.

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker sending traffic around a control.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, commands): undo the call with the AWS CLI, with the table and destination from check 1. Sign the CLI in with `aws sso login --sso-session russetleaf` (the AWS access portal asks for the IAM Identity Center user's name and password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch; then allow the client whose name starts with `botocore-client-`). Each block sets the alert's account's `admin` and `read-only` profiles (russetleaf-onprem's shown; `rl-<account code>-admin` and `rl-<account code>-readonly` otherwise), its Region and the table's ID at the top. First the read-only checks: which account the profile reaches, by its name, then the table's routes and its subnet associations:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    rtb='<route table ID>'
    aws sts get-caller-identity --profile "${p}" --query Arn --output text | cut -d: -f6
    aws organizations describe-account --profile rl-mgmt-readonly \
      --account-id "$(aws sts get-caller-identity --profile "${p}" --query Account --output text)" \
      --query Account.Name --output text
    aws ec2 describe-route-tables --profile "${ro}" --region "${r}" --route-table-ids "${rtb}" \
      --query 'RouteTables[].Routes[].[DestinationCidrBlock,GatewayId,NatGatewayId,VpcPeeringConnectionId,NetworkInterfaceId,State]' --output text
    aws ec2 describe-route-tables --profile "${ro}" --region "${r}" --route-table-ids "${rtb}" \
      --query 'RouteTables[].Associations[].[RouteTableAssociationId,SubnetId,Main]' --output text
    ```

    **Expected:** `assumed-role/AWSReservedSSO_admin_<suffix>/<session name>`; then the alert's account by its name, `russetleaf-onprem` here (any other name: stop, and set `p` and `ro` to that account's profiles); then the table's routes, each with its target (`None` in the columns that do not apply), the one the call wrote among them; then the table's associations, each subnet with its `rtbassoc-` ID, and `True` for a VPC's main table. Then, by the call check 1 shows:
    - **`CreateRoute`** (a route added): delete it:

        ```bash
        p=rl-onprem-admin
        ro=rl-onprem-readonly
        r=us-east-1
        rtb='<route table ID>'
        aws ec2 delete-route --profile "${p}" --region "${r}" \
          --route-table-id "${rtb}" --destination-cidr-block <destination CIDR>
        aws ec2 describe-route-tables --profile "${ro}" --region "${r}" --route-table-ids "${rtb}" \
          --query 'RouteTables[].Routes[].[DestinationCidrBlock,GatewayId,NatGatewayId,VpcPeeringConnectionId,NetworkInterfaceId,State]' --output text
        ```

        **Expected:** nothing from the delete, then the table's routes without that destination.
    - **`ReplaceRoute`** (a route's target changed): put the earlier target back, never delete the route, since it existed before the call. The earlier target is in AWS Config's history of the table:

        ```bash
        ro=rl-onprem-readonly
        r=us-east-1
        rtb='<route table ID>'
        aws configservice get-resource-config-history --profile "${ro}" --region "${r}" \
          --resource-type AWS::EC2::RouteTable --resource-id "${rtb}" --limit 2 \
          --query 'configurationItems[].[configurationItemCaptureTime,configuration]' --output text
        ```

        **Expected:** two configuration items, the newest first; the second, captured before the call, lists in its `routes` the destination with its earlier target (`gatewayId`, `natGatewayId`, `vpcPeeringConnectionId` or `networkInterfaceId`). If only one item is listed, find the earlier target in the route's previous `CreateRoute` or `ReplaceRoute` event, with check 1's query over a longer time range. Then replace the route with it, here a gateway target (`--nat-gateway-id`, `--vpc-peering-connection-id` or `--network-interface-id` for the others):

        ```bash
        p=rl-onprem-admin
        ro=rl-onprem-readonly
        r=us-east-1
        rtb='<route table ID>'
        aws ec2 replace-route --profile "${p}" --region "${r}" --route-table-id "${rtb}" \
          --destination-cidr-block <destination CIDR> --gateway-id <earlier gateway ID>
        aws ec2 describe-route-tables --profile "${ro}" --region "${r}" --route-table-ids "${rtb}" \
          --query 'RouteTables[].Routes[].[DestinationCidrBlock,GatewayId,NatGatewayId,VpcPeeringConnectionId,NetworkInterfaceId,State]' --output text
        ```

        **Expected:** nothing from the replace, then the route with its earlier target and `active`.
    - **`ReplaceRouteTableAssociation`** (a subnet moved to another table): move it back to the table it had, the VPC's main table unless check 1's earlier events show it moved from another, with the subnet's `rtbassoc-` ID from the first block. First the main table's ID:

        ```bash
        ro=rl-onprem-readonly
        r=us-east-1
        aws ec2 describe-route-tables --profile "${ro}" --region "${r}" \
          --filters Name=vpc-id,Values=<VPC ID> Name=association.main,Values=true \
          --query 'RouteTables[].RouteTableId' --output text
        ```

        **Expected:** one `rtb-` ID. A subnet moved off the main table is simply disassociated, since a subnet with no association uses the main table; a subnet moved off another table is put back with `replace-route-table-association`:

        ```bash
        p=rl-onprem-admin
        ro=rl-onprem-readonly
        r=us-east-1
        aws ec2 disassociate-route-table --profile "${p}" --region "${r}" --association-id <rtbassoc- ID>
        aws ec2 replace-route-table-association --profile "${p}" --region "${r}" \
          --association-id <rtbassoc- ID> --route-table-id <earlier route table ID> --query NewAssociationId --output text
        aws ec2 describe-route-tables --profile "${ro}" --region "${r}" \
          --filters Name=association.subnet-id,Values=<subnet ID> \
          --query 'RouteTables[].RouteTableId' --output text
        ```

        Run the line that fits (the disassociation, or the replace). **Expected:** nothing from the disassociation, or a new `rtbassoc-` ID from the replace; then the earlier table's ID, or nothing after a disassociation (the subnet then uses the main table).
    - **`CreateRouteTable`** (a table created): AWS refuses to delete a table a subnet is associated with, so first disassociate each subnet the first block listed (`disassociate-route-table`, above); then delete it:

        ```bash
        p=rl-onprem-admin
        ro=rl-onprem-readonly
        r=us-east-1
        rtb='<route table ID>'
        aws ec2 delete-route-table --profile "${p}" --region "${r}" --route-table-id "${rtb}"
        aws ec2 describe-route-tables --profile "${ro}" --region "${r}" --route-table-ids "${rtb}"
        ```

        **Expected:** nothing from the delete, then `InvalidRouteTableID.NotFound`.
    - **`DeleteRoute`, `DeleteRouteTable`, `DisassociateRouteTable`:** in Phase 1 no code holds a route table, so nothing the design needs was removed and nothing is restored; record it in the incident thread.

    Once a root module manages the VPC (Phase 3), plan and apply it instead.
- **Unexplained:** undo the change first (above), then revoke the identity that made it, and follow [`incident-response.md`](incident-response.md). Find the identity's type in check 1's event, the field `detail_userIdentity_type` (its ARN in `detail_userIdentity_arn`), and sign in to the identity's account with the `admin` permission set: open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), expand the account and choose the `admin` permission set's console link. **Expected:** the account menu at the top right shows that account and `admin`. Then, by the identity's type (risk medium, reversible: a key activated again, the inline policy removed, console access enabled again):
    - **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
    - **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): in the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    - **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
    - **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user):** block the user in the management account with the nine steps of the "Unexplained" fix in [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md): the Deny policy on the user's ID, as a service control policy and in the permission sets' inline policies; the removal of the user's assignments; the end of the portal session; and the disabled user. They are the set's longest procedure, kept in that one runbook, and a hand-off copies them from there in full.
    - **`Root`:** the six steps of the "Unexplained" fix in [`AwsRootUserActivity.md`](AwsRootUserActivity.md), for the management account's root user.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsNetworkGatewayChanged.md`](AwsNetworkGatewayChanged.md); [`AwsVpcChanged.md`](AwsVpcChanged.md).
