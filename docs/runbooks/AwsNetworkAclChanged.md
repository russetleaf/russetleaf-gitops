# Runbook: AwsNetworkAclChanged

- **Alert:** `AwsNetworkAclChanged`
- **Severity:** warning
- **Components:** VPC network ACLs, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.11

## Summary

A network ACL, one of its entries or a subnet's association was created, replaced or deleted. Network ACLs change through OpenTofu; any other change may open a subnet to traffic the design refuses.

## Symptoms

`AwsNetworkAclChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible new path into a subnet: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change, with the entry it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*NetworkAcl.*" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters_networkAclId` names the ACL.
2. **Security Hub:** EC2.21 for that ACL. **Expected:** **Passed**.

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker opening a path.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, a change in `russetleaf-infra`): apply the root module again to restore the ACL.
- **Unexplained:** restore the ACL first, revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsSecurityGroupChanged.md`](AwsSecurityGroupChanged.md); [`AwsRouteTableChanged.md`](AwsRouteTableChanged.md).
