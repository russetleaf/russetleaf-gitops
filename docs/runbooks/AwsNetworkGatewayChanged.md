# Runbook: AwsNetworkGatewayChanged

- **Alert:** `AwsNetworkGatewayChanged`
- **Severity:** warning
- **Components:** VPC internet and customer gateways, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.12

## Summary

An internet gateway was created, attached, detached or deleted, or a customer gateway was created or deleted. Gateways change through OpenTofu; any other change may connect a VPC to the internet or to another network.

## Symptoms

`AwsNetworkGatewayChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible new path between a VPC and outside networks: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*(InternetGateway|CustomerGateway)" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters` names the gateway and the VPC.
2. **Block Public Access:** signed in to the alert's account (`account_id`) with `read-only`, open the [Amazon VPC console](https://console.aws.amazon.com/vpc/) in the alert's Region and choose **Block public access** in the navigation pane (the screen's label; the console's settings page for VPC Block Public Access). **Expected:** the organization's setting, with no exclusion the code does not have. With the AWS CLI instead, after `aws sso login --sso-session russetleaf`, with the account's `read-only` profile (`rl-onprem-readonly` shown) and the alert's Region:

    ```bash
    aws ec2 describe-vpc-block-public-access-options --profile rl-onprem-readonly --region us-east-1 \
      --query 'VpcBlockPublicAccessOptions.[InternetGatewayBlockMode,State]' --output text
    aws ec2 describe-vpc-block-public-access-exclusions --profile rl-onprem-readonly --region us-east-1 \
      --query 'VpcBlockPublicAccessExclusions[].[ExclusionId,ResourceArn,State]' --output text
    ```

    **Expected:** the mode the organization's declarative policy sets (`block-bidirectional`), then no exclusion, or only those the code has.

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker connecting a VPC to the internet.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, a console step or a command): no root module manages an internet or customer gateway in Phase 1 (`git -C ~/GitHub/russetleaf-infra grep -lE 'aws_internet_gateway|aws_customer_gateway' -- envs/` finds none), so an apply restores nothing: remove the gateway, in the console or with the AWS CLI, which do the same four things in the same order: check what uses the gateway, remove the routes that send traffic to it, detach it from its VPC, and delete it ([Add internet access to a subnet](https://docs.aws.amazon.com/vpc/latest/userguide/working-with-igw.html); [Configure route tables](https://docs.aws.amazon.com/vpc/latest/userguide/WorkWithRouteTables.html)). AWS refuses the detach while the VPC holds a public IPv4 address or an Elastic IP address: a resource with one is something running in the VPC, evidence to keep, so record it and bring it to the operator rather than remove it.

    **In the console:** signed in to the alert's account with the `admin` permission set (the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, its name, then its password, then a YubiKey touch; then the account's `admin` console link; **Expected:** the account menu at the top right shows the alert's account and `admin`), in the alert's Region, open the [Amazon VPC console](https://console.aws.amazon.com/vpc/):

    1. **Check what uses it:** choose **Internet gateways** and the gateway's ID from check 1. **Expected:** its **State** and the VPC it is attached to. Then choose **Route tables**, and for each table of that VPC, the **Routes** tab. **Expected:** the routes whose **Target** is the gateway's ID, noted with their table. Then choose **Elastic IPs**. **Expected:** no address associated with an instance or network interface in that VPC; if one is, stop and bring it to the operator.
    2. **Remove the routes to it:** in **Route tables**, select each table noted, choose **Actions**, **Edit routes**, choose **Remove** next to each route whose target is the gateway, and choose **Save changes**. **Expected:** the table's **Routes** tab no longer lists the gateway.
    3. **Detach it:** choose **Internet gateways**, select the check box for the gateway, choose **Actions**, **Detach from VPC**; when prompted for confirmation, choose **Detach internet gateway**. **Expected:** the gateway's **State** shows **Detached** (AWS's page does not name the state; the screen is the check).
    4. **Delete it:** with the gateway still selected, choose **Actions**, **Delete internet gateway**; in the confirmation dialog box, enter `delete` and choose **Delete internet gateway**. **Expected:** **Internet gateways** no longer lists it.

    **With the AWS CLI instead:** sign the CLI in with `aws sso login --sso-session russetleaf` (the AWS access portal asks for the IAM Identity Center user's name and password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch; then allow the client whose name starts with `botocore-client-`). Each block sets the alert's account's `admin` and `read-only` profiles (russetleaf-onprem's shown; `rl-<account code>-admin` and `rl-<account code>-readonly` otherwise), its Region and the gateway's ID at the top. First the read-only checks: which account the profile reaches, by its name, then the gateway's VPC, the routes to it and the public addresses in the VPC:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    igw='<gateway ID>'
    aws sts get-caller-identity --profile "${p}" --query Arn --output text | cut -d: -f6
    aws organizations describe-account --profile rl-mgmt-readonly \
      --account-id "$(aws sts get-caller-identity --profile "${p}" --query Account --output text)" \
      --query Account.Name --output text
    aws ec2 describe-internet-gateways --profile "${ro}" --region "${r}" --internet-gateway-ids "${igw}" \
      --query 'InternetGateways[].Attachments[].[VpcId,State]' --output text
    aws ec2 describe-route-tables --profile "${ro}" --region "${r}" --filters Name=route.gateway-id,Values="${igw}" \
      --query "RouteTables[].[RouteTableId,Routes[?GatewayId=='${igw}'].DestinationCidrBlock]" --output text
    aws ec2 describe-addresses --profile "${ro}" --region "${r}" \
      --query 'Addresses[?NetworkInterfaceId!=`null`].[PublicIp,NetworkInterfaceId]' --output text
    ```

    **Expected:** `assumed-role/AWSReservedSSO_admin_<suffix>/<session name>`; then the alert's account by its name, `russetleaf-onprem` here (any other name: stop, and set `p` and `ro` to that account's profiles); then the gateway's VPC and `available` (nothing when it is not attached); then each route table with the destinations it sends to the gateway; then no Elastic IP address in use (one in that VPC: stop and bring it to the operator). Then remove the routes, detach and delete, with the VPC and each table and destination from the checks:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    igw='<gateway ID>'
    aws ec2 delete-route --profile "${p}" --region "${r}" \
      --route-table-id <route table ID> --destination-cidr-block <destination CIDR>
    aws ec2 detach-internet-gateway --profile "${p}" --region "${r}" \
      --internet-gateway-id "${igw}" --vpc-id <VPC ID>
    aws ec2 delete-internet-gateway --profile "${p}" --region "${r}" --internet-gateway-id "${igw}"
    aws ec2 describe-internet-gateways --profile "${ro}" --region "${r}" --internet-gateway-ids "${igw}"
    ```

    Repeat the `delete-route` line for each route the checks listed; leave out the detach when the gateway was not attached. **Expected:** nothing from each `delete-route`, the detach and the delete, then `InvalidInternetGatewayID.NotFound`. A `DependencyViolation` from the detach names the public address still mapped in the VPC: stop and bring it to the operator.

    **For a customer gateway created by hand** (CLI only; risk low): a VPN connection that uses it would have to go first, so check for one, then delete the gateway:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    cgw='<customer gateway ID>'
    aws ec2 describe-customer-gateways --profile "${ro}" --region "${r}" --customer-gateway-ids "${cgw}" \
      --query 'CustomerGateways[].[IpAddress,State]' --output text
    aws ec2 describe-vpn-connections --profile "${ro}" --region "${r}" \
      --filters Name=customer-gateway-id,Values="${cgw}" \
      --query 'VpnConnections[].[VpnConnectionId,State]' --output text
    ```

    **Expected:** the gateway's outside address and `available`; then no VPN connection, or only `deleted` ones. A VPN connection still `available` joins the account to an outside network: record it and delete it first, with `aws ec2 delete-vpn-connection --profile "${p}" --region "${r}" --vpn-connection-id <vpn- ID>` (**Expected:** nothing; the same `describe-vpn-connections` then shows it `deleting` or `deleted`). Then:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    cgw='<customer gateway ID>'
    aws ec2 delete-customer-gateway --profile "${p}" --region "${r}" --customer-gateway-id "${cgw}"
    aws ec2 describe-customer-gateways --profile "${ro}" --region "${r}" --customer-gateway-ids "${cgw}" \
      --query 'CustomerGateways[].State' --output text
    ```

    **Expected:** nothing from the delete, then `deleted`. Once a root module manages the VPC (Phase 3), plan and apply it instead.
- **Unexplained:** remove the gateway first (above), then revoke the identity that made the change, and follow [`incident-response.md`](incident-response.md). Find the identity's type in check 1's event, the field `detail_userIdentity_type` (its ARN in `detail_userIdentity_arn`), and sign in to the identity's account with the `admin` permission set: open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), expand the account and choose the `admin` permission set's console link. **Expected:** the account menu at the top right shows that account and `admin`. Then, by the identity's type (risk medium, reversible: a key activated again, the inline policy removed, console access enabled again):
    - **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
    - **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): in the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    - **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
    - **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user):** block the user in the management account with the nine steps of the "Unexplained" fix in [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md): the Deny policy on the user's ID, as a service control policy and in the permission sets' inline policies; the removal of the user's assignments; the end of the portal session; and the disabled user. They are the set's longest procedure, kept in that one runbook, and a hand-off copies them from there in full.
    - **`Root`:** the six steps of the "Unexplained" fix in [`AwsRootUserActivity.md`](AwsRootUserActivity.md), for the management account's root user.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsRouteTableChanged.md`](AwsRouteTableChanged.md); [`AwsVpcBlockPublicAccessChanged.md`](AwsVpcBlockPublicAccessChanged.md).
