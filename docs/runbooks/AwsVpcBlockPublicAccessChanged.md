# Runbook: AwsVpcBlockPublicAccessChanged

- **Alert:** `AwsVpcBlockPublicAccessChanged`
- **Severity:** warning
- **Components:** VPC Block Public Access, the organization's declarative policy, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1

## Summary

A VPC Block Public Access exclusion was created, changed or deleted, or the account's Block Public Access options changed. The organization's declarative policy (step 2.0) blocks internet access to VPCs; an exclusion opens a VPC or a subnet to the internet.

## Symptoms

`AwsVpcBlockPublicAccessChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A VPC or subnet reachable from the internet: **SEV2** when unexplained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

Console checks sign in through the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login` (its name, then its password, both from the item, then a YubiKey touch), then expand the account each step names and choose the console link of the `read-only` permission set ([`aws-procedures.md`](aws-procedures.md#sign-in-to-an-aws-account-in-the-console)). **Expected:** the account menu at the top right shows that account and `read-only`.

1. **The change:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="ec2.amazonaws.com" | detail_eventName=~".*VpcBlockPublicAccess.*"
    ```

    **Expected:** an apply recorded at that time; `detail_requestParameters` names the VPC or subnet and the exclusion's mode.
2. **The account's setting:** signed in to the alert's account (`account_id`) with `read-only`, open the [Amazon VPC console](https://console.aws.amazon.com/vpc/) in the alert's Region and choose **Block public access** in the navigation pane (the screen's label). **Expected:** the setting the organization's declarative policy sets (`envs/org`, `policies/declarative-ec2.json`: internet gateway block mode bidirectional, exclusions allowed), and no exclusion the code does not have. With the AWS CLI instead, after `aws sso login --sso-session russetleaf` ([`aws-procedures.md`](aws-procedures.md#sign-in-with-the-aws-cli)), with the account's `read-only` profile (`rl-onprem-readonly` shown) and the alert's Region:

    ```bash
    aws ec2 describe-vpc-block-public-access-options --profile rl-onprem-readonly --region us-east-1 \
      --query 'VpcBlockPublicAccessOptions.[InternetGatewayBlockMode,State]' --output text
    aws ec2 describe-vpc-block-public-access-exclusions --profile rl-onprem-readonly --region us-east-1 \
      --query 'VpcBlockPublicAccessExclusions[].[ExclusionId,ResourceArn,InternetGatewayExclusionMode,State]' --output text
    ```

    **Expected:** `block-bidirectional`, then no exclusion, or only those the code has.

## Likely causes

- An OpenTofu apply of the declarative policy or of an approved exclusion.
- A hand change during debugging.
- An attacker opening a VPC.

## Fixes

- **An apply:** none (risk none).
- **An exclusion made by hand** (risk low, reversible, a command): no root module holds an exclusion in Phase 1, so delete it, with the ID (`vpcbpa-exclude-...`) from check 2, after `aws sso login --sso-session russetleaf`, with the alert's account's `admin` profile (`rl-onprem-admin` shown; `rl-<account code>-admin` otherwise) and its Region:

    ```bash
    aws ec2 delete-vpc-block-public-access-exclusion --profile rl-onprem-admin --region us-east-1 \
      --exclusion-id <exclusion ID> --query 'VpcBlockPublicAccessExclusion.State' --output text
    aws ec2 describe-vpc-block-public-access-exclusions --profile rl-onprem-readonly --region us-east-1 \
      --exclusion-ids <exclusion ID> --query 'VpcBlockPublicAccessExclusions[].State' --output text
    ```

    **Expected:** `delete-in-progress`, then, after a minute, `delete-complete` ([delete-vpc-block-public-access-exclusion](https://docs.aws.amazon.com/cli/latest/reference/ec2/delete-vpc-block-public-access-exclusion.html)).
- **The account's options changed** (the mode is not `block-bidirectional`; risk low, reversible, a change from `russetleaf-infra`): the declarative policy in `envs/org` sets them, so plan and apply `envs/org`, which restores the policy and its attachment if either changed, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out (its read-only checks of the clone and the folder first). Its commands, in `~/GitHub/russetleaf-infra/envs/org` with the CLI signed in:

    ```bash
    export AWS_PROFILE=rl-mgmt-admin
    tofu init
    tofu plan -var-file=org.tfvars -out=org.tfplan
    tofu show -no-color org.tfplan > ~/.local/state/russetleaf/handoff/org-plan.txt
    tofu show -json org.tfplan > /dev/shm/org-plan.json
    python3 ../../tools/check_plan.py /dev/shm/org-plan.json; rm -f /dev/shm/org-plan.json
    ```

    **Expected:** `OpenTofu has been successfully initialized!`; `No changes.`, or a `Plan:` line that changes only the declarative policy or its attachment and destroys nothing; then `0 problem(s)`. After the plan's text is reviewed (searched for secrets first), apply it:

    ```bash
    tofu apply org.tfplan
    rm org.tfplan ~/.local/state/russetleaf/handoff/org-plan.txt
    tofu plan -no-color -var-file=org.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
    unset AWS_PROFILE
    ```

    **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.`; check 2 then prints `block-bidirectional`. If the plan showed `No changes.` and the mode still differs, the policy holds but the account does not follow it: bring it to the operator, since a declarative policy should enforce the setting.
- **Unexplained:** delete the exclusion first (above), revoke the identity by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when no apply explains the change.

## Related

[`AwsNetworkGatewayChanged.md`](AwsNetworkGatewayChanged.md); [`AwsSecurityGroupChanged.md`](AwsSecurityGroupChanged.md).
