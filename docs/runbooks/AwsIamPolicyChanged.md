# Runbook: AwsIamPolicyChanged

- **Alert:** `AwsIamPolicyChanged`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.4

## Summary

An IAM policy was created, versioned, written inline, attached, detached or deleted. Policies change through OpenTofu (`russetleaf-infra`) and IAM Identity Center's provisioning of permission sets; a change by any other identity is a possible privilege escalation or a way back in.

## Symptoms

`AwsIamPolicyChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A wider grant may let an identity do more than its task: **SEV2** when the change is not explained, **SEV3** for an apply.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change, with what it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="iam.amazonaws.com" | detail_recipientAccountId="<the account>" | detail_eventName="<the call>"
    ```

    **Expected:** the identity is an OpenTofu apply recorded at that time (the root module's profile, in the session's record), or IAM Identity Center's service (`sso.amazonaws.com` in `detail_userIdentity_invokedBy` or `detail_sourceIPAddress`). `detail_requestParameters` names the role, user or policy and the policy written.
2. **OpenTofu's view:** the next plan of the root module that owns the role shows no change if the apply made it, or the change to undo if someone else did.

## Likely causes

- An OpenTofu apply.
- IAM Identity Center provisioning a permission set's role in an account.
- A hand change in the console during debugging.
- An attacker granting themselves access.

## Fixes

- **An apply or a provisioning:** none (risk none).
- **A hand change** (risk low, reversible, a change in `russetleaf-infra`): apply the root module again to restore its policy, or bring the change into the code by a pull request.
- **Unexplained:** remove the grant first (detach or delete the policy), revoke the identity's sessions or keys, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when neither an apply nor IAM Identity Center made the change.

## Related

[`AwsBreakGlassSession.md`](AwsBreakGlassSession.md); [`AwsRootUserActivity.md`](AwsRootUserActivity.md).
