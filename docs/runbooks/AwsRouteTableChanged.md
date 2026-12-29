# Runbook: AwsRouteTableChanged

- **Alert:** `AwsRouteTableChanged`
- **Severity:** warning
- **Components:** VPC route tables, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.13

## Summary

A route or a route table was created, replaced, disassociated or deleted. Routes change through OpenTofu; any other change may send a subnet's traffic around the network's controls, for example straight to an internet gateway.

## Symptoms

`AwsRouteTableChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible new path for a subnet's traffic: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change, with the route it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*Route.*" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters_routeTableId` names the table and `detail_requestParameters_destinationCidrBlock` the route.
2. **OpenTofu's view:** the next plan of the root module that owns the VPC shows no change if the apply made it.

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker sending traffic around a control.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, a change in `russetleaf-infra`): apply the root module again to restore the routes.
- **Unexplained:** restore the routes first, revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsNetworkGatewayChanged.md`](AwsNetworkGatewayChanged.md); [`AwsVpcChanged.md`](AwsVpcChanged.md).
