# Runbook: AwsIamPolicyChanged

- **Alert:** `AwsIamPolicyChanged`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.4

## Summary

An IAM policy was created, versioned, written inline, attached, detached or deleted. Policies change through OpenTofu (`russetleaf-infra`) and IAM Identity Center's provisioning of permission sets; a change by any other identity is a possible privilege escalation or a way back in.

## Symptoms

`AwsIamPolicyChanged` in `#rl-security`, naming the identity, the call and the account.

## Impact

A wider grant may let an identity do more than its task: **SEV2** when the change is not explained, **SEV3** for an apply.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

1. **The change, with what it wrote:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventSource="iam.amazonaws.com" | detail_recipientAccountId="<the account>" | detail_eventName="<the call>"
    ```

    **Expected:** the identity is an OpenTofu apply recorded at that time (the root module's profile, in the session's record), or IAM Identity Center's service (`sso.amazonaws.com` in `detail_userIdentity_invokedBy` or `detail_sourceIPAddress`). `detail_requestParameters` names the role, user or policy and the policy written.
2. **OpenTofu's view:** find the root module that owns the role, user or policy that `detail_requestParameters` names, and plan it without applying, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out (steps 1 to 5):

    ```bash
    git -C ~/GitHub/russetleaf-infra grep -l '<role, user or policy name>' -- envs/
    ```

    **Expected:** files under one `envs/<module>/` folder (`envs/org` for IAM Identity Center's permission sets, whose roles are named `AWSReservedSSO_<permission set>_<id>`; `envs/security` or `envs/onprem` for the roles and the user they create). Its plan then shows `No changes.` if an apply made the change, or the change to undo if someone else did. No match means the role, user or policy is not in the code: a hand-made one, to remove under "Fixes".

## Likely causes

- An OpenTofu apply.
- IAM Identity Center provisioning a permission set's role in an account.
- A hand change in the console during debugging.
- An attacker granting themselves access.

## Fixes

- **An apply or a provisioning:** none (risk none).
- **A hand change to a resource in the code** (risk low, reversible, a change from `russetleaf-infra`): plan and apply the root module check 2 found, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out (its read-only checks of the clone and the folder first), or, if the change is wanted, bring it into the code by a pull request instead. For `envs/security`, in `~/GitHub/russetleaf-infra/envs/security` with the CLI signed in (for `envs/org`, `export AWS_PROFILE=rl-mgmt-admin` first, `org.tfvars`, `org.tfplan`, `org-plan` and no `AWS_PROFILE=` on the check; for `envs/onprem`, its Bitwarden variables first, no `-var-file`, `onprem.tfplan`, `onprem-plan` and `AWS_PROFILE=rl-onprem-admin`):

    ```bash
    tofu init
    tofu plan -var-file=security.tfvars -out=security.tfplan
    tofu show -no-color security.tfplan > ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu show -json security.tfplan > /dev/shm/security-plan.json
    AWS_PROFILE=rl-security-admin python3 ../../tools/check_plan.py /dev/shm/security-plan.json; rm -f /dev/shm/security-plan.json
    ```

    **Expected:** `OpenTofu has been successfully initialized!`; a `Plan:` line that changes only the policy `detail_requestParameters` names (an `update in-place`, or a policy attachment added back or removed) and destroys nothing else; then `0 problem(s)`. After the plan's text is reviewed (searched for secrets first), apply it:

    ```bash
    tofu apply security.tfplan
    rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu plan -no-color -var-file=security.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
    ```

    **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.`
- **A policy no code holds** (a hand-made policy or attachment; risk low, reversible, console steps): in the alert's account with the `admin` permission set (the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then the account's `admin` console link), open the [IAM console](https://console.aws.amazon.com/iam/) ([Adding and removing IAM identity permissions](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_manage-attach-detach.html)). For a **managed policy**, choose **Policies** in the navigation pane, select the radio button next to the policy's name, choose **Actions**, then **Detach**, select the role or user `detail_requestParameters` names, and choose **Detach policy**. For an **inline policy**, choose **Roles** or **Users**, then the role's or user's name, the **Permissions** tab, select the checkbox next to the policy and choose **Remove**, then **Remove** in the confirmation box. **Expected:** the role's or user's **Permissions** tab no longer lists the policy. With the AWS CLI instead, for a managed policy attached to a role: `aws iam detach-role-policy --profile <account profile> --role-name <role> --policy-arn <policy ARN>`; for an inline policy: `aws iam delete-role-policy --profile <account profile> --role-name <role> --policy-name <policy name>`; then `aws iam list-attached-role-policies` and `aws iam list-role-policies` with the same `--role-name`. **Expected:** nothing from the detach or delete, then lists without the policy. A role of IAM Identity Center (`AWSReservedSSO_`) cannot be edited in IAM: its permission set is changed in `envs/org` instead.
- **Unexplained:** remove the grant first (one of the two fixes above), revoke the identity that made it by its type (`detail_userIdentity_type`), as [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) sets out, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when neither an apply nor IAM Identity Center made the change.

## Related

[`AwsBreakGlassSession.md`](AwsBreakGlassSession.md); [`AwsRootUserActivity.md`](AwsRootUserActivity.md).
