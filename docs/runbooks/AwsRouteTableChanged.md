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

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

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
- **A hand change** (risk low, reversible, a command): remove the route the change added, with the table and destination from check 1, after `aws sso login --sso-session russetleaf`, with the alert's account's `admin` profile (`rl-onprem-admin` shown; `rl-<account code>-admin` otherwise) and its Region:

    ```bash
    aws ec2 delete-route --profile rl-onprem-admin --region us-east-1 \
      --route-table-id <route table ID> --destination-cidr-block <destination CIDR>
    aws ec2 describe-route-tables --profile rl-onprem-readonly --region us-east-1 \
      --route-table-ids <route table ID> --query 'RouteTables[].Routes[].[DestinationCidrBlock,GatewayId,State]' --output text
    ```

    **Expected:** nothing from the delete, then the table's routes without that destination. A route table created by hand (`CreateRouteTable`) with no subnet associated is deleted with `aws ec2 delete-route-table --profile rl-onprem-admin --region us-east-1 --route-table-id <route table ID>`. **Expected:** nothing, and `describe-route-tables` with its ID then answers `InvalidRouteTableID.NotFound`. Once a root module manages the VPC (Phase 3), plan and apply it instead, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out.
- **Unexplained:** remove the route first (above), revoke the identity by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsNetworkGatewayChanged.md`](AwsNetworkGatewayChanged.md); [`AwsVpcChanged.md`](AwsVpcChanged.md).
