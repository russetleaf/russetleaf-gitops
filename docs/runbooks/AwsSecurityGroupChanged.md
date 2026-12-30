# Runbook: AwsSecurityGroupChanged

- **Alert:** `AwsSecurityGroupChanged`
- **Severity:** warning
- **Components:** EC2 security groups, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.10

## Summary

A security group, or one of its ingress or egress rules, was created, changed or deleted. Security groups change through OpenTofu; any other change may open a port to the internet or between networks the design keeps apart.

## Symptoms

`AwsSecurityGroupChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible new path into a resource: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change, with the rules it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*SecurityGroup.*" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters_groupId` names the group, and `detail_requestParameters` the rule.
2. **Security Hub:** signed in to `russetleaf-security-tooling`, Security Hub's delegated administrator, with `read-only`, open the [Security Hub CSPM console](https://console.aws.amazon.com/securityhub/) in `us-east-1`, choose **Controls** in the navigation pane, and for each of `EC2.2`, `EC2.18` and `EC2.19`, search for the control, choose it, and find the finding for the group's ID. **Expected:** **Passed** for each (a new finding can take up to a day after the change; the screen's labels decide).

## Likely causes

- An OpenTofu apply.
- A service that manages its own security groups (an EKS cluster in Phase 3).
- A hand change during debugging.
- An attacker opening a path.

## Fixes

- **An apply, or a service's own change:** none (risk none).
- **A hand change** (risk low, reversible, a command): no root module manages a security group in Phase 1 (`git -C ~/GitHub/russetleaf-infra grep -l aws_security_group -- envs/` finds none), so an apply restores nothing: remove the rule the change added, by its rule ID (`sgr-...`, in the call's `detail_responseElements`, or listed by the first command below), after `aws sso login --sso-session russetleaf`, with the alert's account's `admin` profile (`rl-onprem-admin` shown; `rl-<account code>-admin` otherwise) and its Region:

    ```bash
    aws ec2 describe-security-group-rules --profile rl-onprem-readonly --region us-east-1 \
      --filters Name=group-id,Values=<group ID> \
      --query 'SecurityGroupRules[].[SecurityGroupRuleId,IsEgress,IpProtocol,FromPort,ToPort,CidrIpv4]' --output text
    aws ec2 revoke-security-group-ingress --profile rl-onprem-admin --region us-east-1 \
      --group-id <group ID> --security-group-rule-ids <rule ID> --query Return --output text
    ```

    Use `revoke-security-group-egress` for an outbound rule (`IsEgress` `True`). **Expected:** the group's rules, the added one among them; then `True`. Run the first command again: the rule is gone. A group created by hand with no network interface using it is deleted with `aws ec2 delete-security-group --profile rl-onprem-admin --region us-east-1 --group-id <group ID>`. A group that an AWS service manages (an EKS cluster's, from Phase 3) is left to that service. Once a root module manages the VPC (Phase 3), plan and apply it instead, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out.
- **Unexplained:** remove the rule first (above), revoke the identity by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply or service explains the change.

## Related

[`AwsNetworkAclChanged.md`](AwsNetworkAclChanged.md); [`AwsVpcBlockPublicAccessChanged.md`](AwsVpcBlockPublicAccessChanged.md).
