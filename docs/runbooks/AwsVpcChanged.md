# Runbook: AwsVpcChanged

- **Alert:** `AwsVpcChanged`
- **Severity:** warning
- **Components:** VPCs and peering connections, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.14

## Summary

A VPC was created, changed or deleted, a VPC peering connection was requested, accepted, rejected or deleted, or a VPC's ClassicLink changed. VPCs change through OpenTofu; any other change may join a VPC to another account's network.

## Symptoms

`AwsVpcChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible path to or from another network: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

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
- **A hand change** (risk low, reversible, a change in `russetleaf-infra`): apply the root module again to restore the VPC.
- **Unexplained:** delete the peering connection or undo the change first, revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsRouteTableChanged.md`](AwsRouteTableChanged.md); [`AwsVpcBlockPublicAccessChanged.md`](AwsVpcBlockPublicAccessChanged.md).
