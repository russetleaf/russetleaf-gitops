# Runbook: AwsNetworkAclChanged

- **Alert:** `AwsNetworkAclChanged`
- **Severity:** warning
- **Components:** VPC network ACLs, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.11

## Summary

A network ACL, one of its entries or a subnet's association was created, replaced or deleted. Network ACLs change through OpenTofu; any other change may open a subnet to traffic the design refuses.

## Symptoms

`AwsNetworkAclChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A possible new path into a subnet: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change, with the entry it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*NetworkAcl.*" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters_networkAclId` names the ACL.
2. **Security Hub:** signed in to `russetleaf-security-tooling`, Security Hub's delegated administrator, with `read-only`, open the [Security Hub CSPM console](https://console.aws.amazon.com/securityhub/) in `us-east-1`, choose **Controls** in the navigation pane, search for `EC2.21`, choose it, and find the finding for the ACL's ID. **Expected:** **Passed** (a new finding can take up to a day after the change; the screen's labels decide).

## Likely causes

- An OpenTofu apply.
- A hand change during debugging.
- An attacker opening a path.

## Fixes

- **An apply:** none (risk none).
- **A hand change** (risk low, reversible, a command): no root module manages a network ACL in Phase 1 (`git -C ~/GitHub/russetleaf-infra grep -l aws_network_acl -- envs/` finds none), so an apply restores nothing: remove what the change added, with the IDs from check 1, after `aws sso login --sso-session russetleaf`, with the alert's account's `admin` profile (`rl-onprem-admin` shown; `rl-<account code>-admin` otherwise) and its Region. For an entry added to an ACL (`CreateNetworkAclEntry`, `ReplaceNetworkAclEntry`), with the rule number and direction from `detail_requestParameters`:

    ```bash
    aws ec2 delete-network-acl-entry --profile rl-onprem-admin --region us-east-1 \
      --network-acl-id <ACL ID> --rule-number <rule number> --ingress
    aws ec2 describe-network-acls --profile rl-onprem-admin --region us-east-1 \
      --network-acl-ids <ACL ID> --query 'NetworkAcls[].Entries[].[RuleNumber,Egress,RuleAction,CidrBlock]' --output text
    ```

    Use `--egress` instead of `--ingress` for an outbound entry. **Expected:** nothing from the delete, then the ACL's entries without that rule number in that direction. For an ACL created by hand (`CreateNetworkAcl`), with no subnet associated: `aws ec2 delete-network-acl --profile rl-onprem-admin --region us-east-1 --network-acl-id <ACL ID>`, then `aws ec2 describe-network-acls --profile rl-onprem-admin --region us-east-1 --network-acl-ids <ACL ID>`. **Expected:** nothing from the delete, then `InvalidNetworkAclID.NotFound`. Once a root module manages the VPC (Phase 3), plan and apply it instead, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out.
- **Unexplained:** remove the entry or ACL first (the commands above), revoke the identity by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsSecurityGroupChanged.md`](AwsSecurityGroupChanged.md); [`AwsRouteTableChanged.md`](AwsRouteTableChanged.md).
