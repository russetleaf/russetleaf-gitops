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

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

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
- **A hand change** (risk low, reversible, a command): no root module manages a VPC or a peering connection in Phase 1 (`git -C ~/GitHub/russetleaf-infra grep -lE 'resource "aws_(default_)?vpc' -- envs/` finds none; the default VPCs were deleted in step 2.0), so an apply restores nothing: remove what the change made, with the IDs from check 1, after `aws sso login --sso-session russetleaf` ([`aws-procedures.md`](aws-procedures.md#sign-in-with-the-aws-cli)), with the alert's account's `admin` profile (`rl-onprem-admin` shown; `rl-<account code>-admin` otherwise) and its Region. For a peering connection:

    ```bash
    aws ec2 delete-vpc-peering-connection --profile rl-onprem-admin --region us-east-1 \
      --vpc-peering-connection-id <pcx- ID> --query Return --output text
    aws ec2 describe-vpc-peering-connections --profile rl-onprem-readonly --region us-east-1 \
      --vpc-peering-connection-ids <pcx- ID> --query 'VpcPeeringConnections[].Status.Code' --output text
    ```

    **Expected:** `True`, then `deleted` (or `deleting`). For a VPC created by hand, delete its subnets, internet gateway and security groups first, then the VPC: `aws ec2 delete-vpc --profile rl-onprem-admin --region us-east-1 --vpc-id <VPC ID>`. **Expected:** nothing, and `aws ec2 describe-vpcs --profile rl-onprem-readonly --region us-east-1 --vpc-ids <VPC ID>` then answers `InvalidVpcID.NotFound`. A default VPC created again by hand (`CreateDefaultVpc`) is deleted with `scripts/aws/delete-default-vpcs.sh --apply --profile <account admin profile>` from the `russetleaf-infra` clone, as the [AWS management account setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/aws-management-account/)'s Part 4 does. **Expected:** `Deleted vpc-<ID>, 1 internet gateway(s) and <n> subnet(s).` and exit code `0`. Once a root module manages the VPC (Phase 3), plan and apply it instead, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out.
- **Unexplained:** delete the peering connection or undo the change first (above), revoke the identity by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsRouteTableChanged.md`](AwsRouteTableChanged.md); [`AwsVpcBlockPublicAccessChanged.md`](AwsVpcBlockPublicAccessChanged.md).
