# Runbook: AwsNetworkGatewayChanged

- **Alert:** `AwsNetworkGatewayChanged`
- **Severity:** warning
- **Components:** VPC internet and customer gateways, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.12

## Summary

An internet gateway was created, attached, detached or deleted, or a customer gateway was created or deleted. Gateways change through OpenTofu; any other change may connect a VPC to the internet or to another network.

## Symptoms

`AwsNetworkGatewayChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible new path between a VPC and outside networks: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*(InternetGateway|CustomerGateway)" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters` names the gateway and the VPC.
2. **Block Public Access:** in the account, **VPC**, **Block public access**. **Expected:** the organization's setting, with no exclusion the code does not have.

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker connecting a VPC to the internet.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, a change in `russetleaf-infra`): apply the root module again to restore the gateways.
- **Unexplained:** detach the gateway first, revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsRouteTableChanged.md`](AwsRouteTableChanged.md); [`AwsVpcBlockPublicAccessChanged.md`](AwsVpcBlockPublicAccessChanged.md).
