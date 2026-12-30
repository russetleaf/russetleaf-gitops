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

    **A VPC created by hand:** AWS deletes a VPC only once its security groups other than the default, network ACLs other than the default, subnets, route tables other than the main one, internet gateways and egress-only internet gateways are gone; the default ones go with the VPC. AWS's [VPC deletion procedure for the command line](https://docs.aws.amazon.com/vpc/latest/userguide/delete-vpc.html#delete-vpc-cli) gives the order: "You must use these commands in this order". First what it holds (read-only):

    ```bash
    ro=rl-onprem-readonly
    r=us-east-1
    vpc='<VPC ID>'
    aws ec2 describe-vpcs --profile "${ro}" --region "${r}" --vpc-ids "${vpc}" --query 'Vpcs[].[CidrBlock,IsDefault,State]' --output text
    aws ec2 describe-network-interfaces --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'NetworkInterfaces[].[NetworkInterfaceId,InterfaceType,Description]' --output text
    aws ec2 describe-security-groups --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query "SecurityGroups[?GroupName!='default'].GroupId" --output text
    aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'NetworkAcls[?!IsDefault].NetworkAclId' --output text
    aws ec2 describe-subnets --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'Subnets[].SubnetId' --output text
    aws ec2 describe-route-tables --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'RouteTables[?length(Associations[?Main]) == `0`].RouteTableId' --output text
    aws ec2 describe-internet-gateways --profile "${ro}" --region "${r}" --filters Name=attachment.vpc-id,Values="${vpc}" \
      --query 'InternetGateways[].InternetGatewayId' --output text
    aws ec2 describe-egress-only-internet-gateways --profile "${ro}" --region "${r}" \
      --query "EgressOnlyInternetGateways[?Attachments[?VpcId=='${vpc}']].EgressOnlyInternetGatewayId" --output text
    ```

    **Expected:** the VPC's range, `False` and `available`; then **no network interface**: one means something runs in the VPC (an instance, an endpoint, a load balancer), which is evidence: stop, record it and bring it to the operator before deleting anything; then the security groups, network ACLs, subnets, route tables, internet gateways and egress-only internet gateways (`eigw-...`) to delete, each line empty when there are none. Then delete them in that order, and the VPC:

    ```bash
    p=rl-onprem-admin
    ro=rl-onprem-readonly
    r=us-east-1
    vpc='<VPC ID>'
    for sg in $(aws ec2 describe-security-groups --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query "SecurityGroups[?GroupName!='default'].GroupId" --output text); do
      aws ec2 delete-security-group --profile "${p}" --region "${r}" --group-id "${sg}" >/dev/null && echo "deleted ${sg}"
    done
    for a in $(aws ec2 describe-network-acls --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'NetworkAcls[?!IsDefault].NetworkAclId' --output text); do
      aws ec2 delete-network-acl --profile "${p}" --region "${r}" --network-acl-id "${a}" && echo "deleted ${a}"
    done
    for s in $(aws ec2 describe-subnets --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'Subnets[].SubnetId' --output text); do
      aws ec2 delete-subnet --profile "${p}" --region "${r}" --subnet-id "${s}" && echo "deleted ${s}"
    done
    for t in $(aws ec2 describe-route-tables --profile "${ro}" --region "${r}" --filters Name=vpc-id,Values="${vpc}" \
      --query 'RouteTables[?length(Associations[?Main]) == `0`].RouteTableId' --output text); do
      aws ec2 delete-route-table --profile "${p}" --region "${r}" --route-table-id "${t}" && echo "deleted ${t}"
    done
    for g in $(aws ec2 describe-internet-gateways --profile "${ro}" --region "${r}" --filters Name=attachment.vpc-id,Values="${vpc}" \
      --query 'InternetGateways[].InternetGatewayId' --output text); do
      aws ec2 detach-internet-gateway --profile "${p}" --region "${r}" --internet-gateway-id "${g}" --vpc-id "${vpc}" &&
        aws ec2 delete-internet-gateway --profile "${p}" --region "${r}" --internet-gateway-id "${g}" && echo "deleted ${g}"
    done
    for e in $(aws ec2 describe-egress-only-internet-gateways --profile "${ro}" --region "${r}" \
      --query "EgressOnlyInternetGateways[?Attachments[?VpcId=='${vpc}']].EgressOnlyInternetGatewayId" --output text); do
      aws ec2 delete-egress-only-internet-gateway --profile "${p}" --region "${r}" --egress-only-internet-gateway-id "${e}" \
        --query ReturnCode --output text >/dev/null && echo "deleted ${e}"
    done
    aws ec2 delete-vpc --profile "${p}" --region "${r}" --vpc-id "${vpc}" && echo "deleted ${vpc}"
    aws ec2 describe-vpcs --profile "${ro}" --region "${r}" --vpc-ids "${vpc}"
    ```

    **Expected:** a `deleted sg-...` line for each security group, `deleted acl-...` for each network ACL, `deleted subnet-...` for each subnet, `deleted rtb-...` for each route table, `deleted igw-...` for each internet gateway and `deleted eigw-...` for each egress-only internet gateway the checks listed ([delete-egress-only-internet-gateway](https://docs.aws.amazon.com/cli/latest/reference/ec2/delete-egress-only-internet-gateway.html) returns `ReturnCode` `true` on success); then `deleted vpc-...`; then `InvalidVpcID.NotFound`. A `DependencyViolation` names what still holds the resource: a security group that another group's rule refers to goes once that rule is revoked (`aws ec2 revoke-security-group-ingress --profile "${p}" --region "${r}" --group-id <referring group ID> --security-group-rule-ids <rule ID>`, which prints `True` with `--query Return --output text`), and an internet gateway with a public address still mapped is brought to the operator; then run the block again.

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

    **Expected:** `==> rl-onprem-admin in us-east-1`, then `Deleted vpc-<ID>, 1 internet gateway(s) and <n> subnet(s).` and `exit 0`. `exit 65`, with `has <n> network interface(s)`, means something uses it: stop and bring it to the operator. In Phase 1 these commands are the whole fix. In Phase 3 the VPC is held by the root module `envs/aws`, which only its CI workflows apply (the [Phase 3 step 1.3 spec](https://docs.russetleaf.dev/specs/phase-3/1.3-network/)); the step that builds it adds its steps to this runbook.
- **Unexplained:** delete the peering connection or undo the change first (above), then revoke the identity that made it, and follow [`incident-response.md`](incident-response.md). Find the identity's type in check 1's event, the field `detail_userIdentity_type` (its ARN in `detail_userIdentity_arn`), and sign in to the identity's account with the `admin` permission set: open the AWS access portal, `https://russetleaf.awsapps.com/start`, sign in as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), expand the account and choose the `admin` permission set's console link. **Expected:** the account menu at the top right shows that account and `admin`. Then, by the identity's type (risk medium, reversible: a key activated again, the inline policy removed, console access enabled again):
    - **`IAMUser`, a console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
    - **`IAMUser`, an access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): in the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    - **`AssumedRole` of an IAM role** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets"); for those, use the next item.
    - **`AssumedRole` of an `AWSReservedSSO_` role (an IAM Identity Center user)** (risk medium, reversible): the role `AWSReservedSSO_<permission set>_<id>` is one IAM Identity Center owns, so its sessions are not revoked in the IAM console; AWS's procedure blocks the user's active role sessions with a Deny policy on the user's ID, then ends the user's access in IAM Identity Center ([Revoke user access](https://docs.aws.amazon.com/singlesignon/latest/userguide/revoke-user-permissions.html); [Use a Deny policy to revoke active user permissions](https://docs.aws.amazon.com/singlesignon/latest/userguide/prereqs-revoking-user-permissions.html)). The Deny policy reaches the member accounts as a service control policy (step 4), and the management account through the inline policy of each permission set the user holds there (step 5), since "SCPs don't affect users or roles in the management account" ([Service control policies](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html)). Whether the service control policy is deployed in advance with a placeholder ID, as AWS recommends, is a decision pending the operator (the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 8); until it is answered, step 4 creates it during the incident. In the management account, in this order:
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
            - **Detach and delete the service control policy** (when step 4 created it; once it is deployed in advance, edit it to put the placeholder ID back instead and choose **Save changes**): in the [AWS Organizations console](https://console.aws.amazon.com/organizations/v2), open the [**Service control policies**](https://console.aws.amazon.com/organizations/v2/home/policies/service-control-policy) page and choose `DenyRevokedIdentityCenterUsers`; on the **Targets** tab, choose the radio button next to the organization's root and choose **Detach**, then **Detach** in the confirmation dialog box; with no target left, choose **Delete** at the top of the page, enter `DenyRevokedIdentityCenterUsers` in the confirmation dialog box, and choose **Delete** ([detaching](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_detach.html) and [deleting](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_delete.html) an SCP). **Expected:** after **Detach**, "The list of attached SCPs is updated" and the **Targets** tab lists nothing; after **Delete**, the **Service control policies** page no longer lists `DenyRevokedIdentityCenterUsers`, while `FullAWSAccess` is still listed. With the AWS CLI instead, first sign the CLI in and check, read-only, which account the profile reaches, by its name (the account's ID is not published). `aws sso login` opens the browser at the AWS access portal, `https://russetleaf.awsapps.com/start`, which asks, in this order, for the IAM Identity Center user's name and its password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a YubiKey touch (no PIN); then allow access for the client whose name starts with `botocore-client-`:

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
            - **Remove the Deny statement from each permission set's inline policy:** in the console as in step 5 (**Change permission sets**, remove the statement, **Save changes**, then **Update** on the **Permission sets** tab and **Update** on the **Update permissions** page), or with the AWS CLI as in step 5, by `put-inline-policy-to-permission-set` with the earlier statements only, or `aws sso-admin delete-inline-policy-from-permission-set --profile "${p}" --instance-arn "${inst}" --permission-set-arn "${ps}"` when there were none, each followed by `provision-permission-set` until it shows `SUCCEEDED`. **Expected:** `get-inline-policy-for-permission-set` (step 5) prints the earlier inline policy, or an empty line or `None`, with no statement naming the user's ID. Then the next plan of `russetleaf-infra/envs/org` shows no change to the permission sets' inline policies.
    - **`Root`** (risk high, the steps are reversible except a deletion the attacker made; console steps, root only, since none of them can be done as an IAM role), for the management account's root user, in this order:
        1. **Sign in as root:** open `https://console.aws.amazon.com/`, choose **Root user**, enter the **Username** of the Bitwarden item `AWS russetleaf-management - root login` under **Root user email address**, choose **Next**, enter the item's **Password** and choose **Sign in**, then touch the YubiKey the browser asks for (`yubikey-primary` or `yubikey-backup`). **Expected:** the console opens, and the account menu at the top right shows `russetleaf-management` and the root user. If the password is refused, the attacker has changed it: on the sign-in page, choose **Forgot password?** and reset it from the root email address ([Reset a lost or forgotten root user password](https://docs.aws.amazon.com/IAM/latest/UserGuide/reset-root-password.html)), then go on. If MFA is refused (the attacker has removed both YubiKeys from the account, or both are lost), recover with the alternative factors, as the [AWS management account setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/aws-management-account/#if-something-goes-wrong) ("Lost both YubiKeys") sets them out: on the root sign-in page, choose **Troubleshoot MFA**, then **Sign in using alternative factors**. AWS sends a link to the root email address, then calls the phone number on the account. There are no recovery codes, which is why the root email address and the phone number are kept current in the break-glass kit. **Expected:** the email from AWS in the root email group's mailbox (the operator's Workspace mailbox), whose link leads to the call to the account's phone number, and then the console, signed in as root. If neither the email nor the call works (an attacker may have changed both), contact AWS Support, and declare the incident SEV1 at once.
        2. **Change the root password** ([Change the password for the AWS account root user](https://docs.aws.amazon.com/IAM/latest/UserGuide/root-user-password.html)): choose the account name in the upper right corner, then **Security Credentials**; on the **Account** page, next to **Account settings**, choose **Edit** (the console asks to sign in again); on the **Update account settings** page, under **Password**, choose **Edit**; on the **Update your password** page, fill in **Current password**, **New password** and **Confirm new password**, the new one an [account password](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#generated-passwords-and-passphrases) (24 characters: `A-Z`, `a-z`, `0-9` and `!@#$%^&*`) generated in the Bitwarden item `AWS russetleaf-management - root login` and saved there first; choose **Save changes**. **Expected:** the account settings again, with no error. Then **check the item** ([check of a new Bitwarden item](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#checking-a-new-bitwarden-item)): searching Bitwarden for `AWS russetleaf-management - root login` finds exactly one item, its **Username** and **Password** filled, nothing revealed; it **works** when a sign-out and a root sign-in with the password copied from the item, and a YubiKey, succeed; and the **old password is refused**: a sign-in with it (the item's **Password history**) fails. <!-- style: allow -->
        3. **Remove the attacker's MFA devices** ([Deactivate an MFA device](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_disable.html)): choose the account name, then **Security credentials**; if necessary, choose **Continue to Security credentials**; in the **Multi-factor authentication (MFA)** section, for each device other than `yubikey-primary` and `yubikey-backup`, choose the radio button next to it and choose **Remove**, then **Remove**. **Expected:** only `yubikey-primary` and `yubikey-backup` are listed, and the root email address receives AWS's message that a device was deactivated, from `@amazon.com` or `@aws.amazon.com`, for each one removed.
        4. **Delete any root access key** ([Delete access keys for the root user](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_root-user_manage_delete-key.html)): on the same page, in the **Access keys** section, select the key, choose **Actions**, then **Delete**; in the **Delete <access key ID>** dialog box, choose **Deactivate**, enter the access key ID, and choose **Delete**. **Expected:** the **Access keys** section is empty, as the account always keeps it.
        5. **Check the alternate contacts and the root email address** on the **Account** page (choose the account name, then **Account**): the email address, the phone number and the **Alternate contacts** are still the operator's and the account's group address. **Expected:** unchanged; a change is the attacker's, and is put back with **Edit** and **Update** (the contacts are managed by `envs/org`, whose next plan shows any difference).
        6. Follow [`incident-response.md`](incident-response.md). For a member account's root user, these steps do not apply as written: how its root is reached and secured is brought to the operator during the incident.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsRouteTableChanged.md`](AwsRouteTableChanged.md); [`AwsVpcBlockPublicAccessChanged.md`](AwsVpcBlockPublicAccessChanged.md).
