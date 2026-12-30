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

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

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
- **A hand change** (risk low, reversible, a console step or a command): no root module manages an internet or customer gateway in Phase 1 (`git -C ~/GitHub/russetleaf-infra grep -lE 'aws_internet_gateway|aws_customer_gateway' -- envs/` finds none), so an apply restores nothing: remove the gateway. Signed in to the alert's account with the `admin` permission set (the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then the account's `admin` console link), in the alert's Region, open the [Amazon VPC console](https://console.aws.amazon.com/vpc/), choose **Internet gateways**, select the check box for the gateway from check 1, choose **Actions**, **Detach from VPC**, and choose **Detach internet gateway**; when prompted for confirmation, choose **Detach internet gateway** ([Add internet access to a subnet](https://docs.aws.amazon.com/vpc/latest/userguide/working-with-igw.html)). **Expected:** the gateway is listed with no VPC (AWS's page does not name the state shown; the screen is the check). With the AWS CLI instead (the account's `admin` profile, `rl-onprem-admin` shown, and the alert's Region), the detach, then the delete of the gateway created by hand:

    ```bash
    aws ec2 detach-internet-gateway --profile rl-onprem-admin --region us-east-1 \
      --internet-gateway-id <gateway ID> --vpc-id <VPC ID>
    aws ec2 delete-internet-gateway --profile rl-onprem-admin --region us-east-1 \
      --internet-gateway-id <gateway ID>
    aws ec2 describe-internet-gateways --profile rl-onprem-readonly --region us-east-1 \
      --internet-gateway-ids <gateway ID>
    ```

    **Expected:** nothing from the detach and the delete, then `InvalidInternetGatewayID.NotFound`. For a customer gateway created by hand: `aws ec2 delete-customer-gateway --profile rl-onprem-admin --region us-east-1 --customer-gateway-id <gateway ID>`. **Expected:** nothing, and `describe-customer-gateways` with `--customer-gateway-ids <gateway ID>` then shows it `deleted`. Once a root module manages the VPC (Phase 3), plan and apply it instead, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out.
- **Unexplained:** detach the gateway first (above), revoke the identity by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsRouteTableChanged.md`](AwsRouteTableChanged.md); [`AwsVpcBlockPublicAccessChanged.md`](AwsVpcBlockPublicAccessChanged.md).
