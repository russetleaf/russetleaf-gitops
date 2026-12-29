# Runbook: AwsSecurityGroupChanged

- **Alert:** `AwsSecurityGroupChanged`
- **Severity:** warning
- **Components:** EC2 security groups, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.10

## Summary

A security group, or one of its ingress or egress rules, was created, changed or deleted. Security groups change through OpenTofu; any other change may open a port to the internet or between networks the design keeps apart.

## Symptoms

`AwsSecurityGroupChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible new path into a resource: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change, with the rules it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*SecurityGroup.*" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters_groupId` names the group, and `detail_requestParameters` the rule.
2. **Security Hub:** EC2.2, EC2.18 and EC2.19 for that group. **Expected:** **Passed**.

## Likely causes

- An OpenTofu apply.
- A service that manages its own security groups (an EKS cluster in Phase 3).
- A hand change during debugging.
- An attacker opening a path.

## Fixes

- **An apply, or a service's own change:** none (risk none).
- **A hand change** (risk low, reversible, a change in `russetleaf-infra`): apply the root module again to restore the group's rules.
- **Unexplained:** remove the rule first, revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply or service explains the change.

## Related

[`AwsNetworkAclChanged.md`](AwsNetworkAclChanged.md); [`AwsVpcBlockPublicAccessChanged.md`](AwsVpcBlockPublicAccessChanged.md).
