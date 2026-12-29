# Runbook: AwsVpcBlockPublicAccessChanged

- **Alert:** `AwsVpcBlockPublicAccessChanged`
- **Severity:** warning
- **Components:** VPC Block Public Access, the organization's declarative policy, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1

## Summary

A VPC Block Public Access exclusion was created, changed or deleted, or the account's Block Public Access options changed. The organization's declarative policy (step 2.0) blocks internet access to VPCs; an exclusion opens a VPC or a subnet to the internet.

## Symptoms

`AwsVpcBlockPublicAccessChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A VPC or subnet reachable from the internet: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*VpcBlockPublicAccess.*"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters` names the VPC or subnet and the exclusion's mode.
2. **The account's setting:** in the account, **VPC**, **Block public access**. **Expected:** the setting and exclusions the code has.

## Likely causes

- An OpenTofu apply of the declarative policy or of an approved exclusion.
- A hand change during debugging.
- An attacker opening a VPC.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, a change in `russetleaf-infra`): delete the exclusion, or apply the root module again to restore the options.
- **Unexplained:** delete the exclusion first, revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsNetworkGatewayChanged.md`](AwsNetworkGatewayChanged.md); [`AwsSecurityGroupChanged.md`](AwsSecurityGroupChanged.md).
