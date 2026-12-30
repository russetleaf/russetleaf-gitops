# Runbook: AwsUnauthorizedApiCalls

- **Alert:** `AwsUnauthorizedApiCalls`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.2

## Summary

AWS refused a call with an `UnauthorizedOperation` or `AccessDenied` error. One refusal is usually a missing permission; many, across services, for one identity, are the pattern of stolen credentials being tried out (cloud discovery).

## Symptoms

`AwsUnauthorizedApiCalls` in `#rl-security`, naming the identity, the call, the error and the account. The alert fires again every 5 minutes while refusals continue.

## Impact

None by itself, since the call was refused: **SEV3** for a missing permission, **SEV2** when the identity's credentials may be stolen.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

1. **The identity's refusals in the last hour:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_userIdentity_arn="<the identity>" | detail_errorCode=~"(.*UnauthorizedOperation|AccessDenied.*)"
    ```

    **Expected:** one call, or a few, matching a task under way (a new OpenTofu module, a new controller in the cluster, a console page the permission set cannot read). Many different calls across services, or calls from an address the project does not use (`detail_sourceIPAddress`), point to stolen credentials.
2. **The identity's successful calls in the same hour:** the same query with `| detail_errorCode=""`. **Expected:** the identity's usual work.

## Likely causes

- A role or the cluster's IAM user missing a permission a new task needs.
- The console reading a page the permission set may not read.
- Stolen credentials being tried out.

## Fixes

- **A missing permission** (risk low, reversible, a change in `russetleaf-infra`): grant the permission the task needs, as `AGENTS.md` sets out ("A credential is created with the permissions of every step that uses it"), by a pull request to the root module that owns the identity (found with `git -C ~/GitHub/russetleaf-infra grep -l '<role or user name>' -- envs/`), then plan and apply it once merged, as [`aws-procedures.md`](aws-procedures.md#plan-and-apply-a-root-module) sets out; or stop the task that needs it. For `envs/security`, in `~/GitHub/russetleaf-infra/envs/security` with the CLI signed in (for `envs/org`, `export AWS_PROFILE=rl-mgmt-admin` first, `org.tfvars`, `org.tfplan`, `org-plan` and no `AWS_PROFILE=` on the check; for `envs/onprem`, its Bitwarden variables first, no `-var-file`, `onprem.tfplan`, `onprem-plan` and `AWS_PROFILE=rl-onprem-admin`):

    ```bash
    tofu init
    tofu plan -var-file=security.tfvars -out=security.tfplan
    tofu show -no-color security.tfplan > ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu show -json security.tfplan > /dev/shm/security-plan.json
    AWS_PROFILE=rl-security-admin python3 ../../tools/check_plan.py /dev/shm/security-plan.json; rm -f /dev/shm/security-plan.json
    ```

    **Expected:** `OpenTofu has been successfully initialized!`; a `Plan:` line that changes only the identity's policy the pull request changed, and destroys nothing; then `0 problem(s)`. After the plan's text is reviewed (searched for secrets first), apply it:

    ```bash
    tofu apply security.tfplan
    rm security.tfplan ~/.local/state/russetleaf/handoff/security-plan.txt
    tofu plan -no-color -var-file=security.tfvars 2>&1 | grep -E '^(No changes|Plan:)'
    ```

    **Expected:** `Apply complete!` with the plan's numbers, then `No changes. Your infrastructure matches the configuration.`; check 1's query then shows no new refusal for the task's call.
- **Possibly stolen credentials** (risk medium, reversible): revoke the identity by its type (`detail_userIdentity_type`), in its account with the `admin` permission set (the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then the account's `admin` console link), then follow [`incident-response.md`](incident-response.md):
    - **An IAM user's access key** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, then the user's name; on the **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**, then **Deactivate** in the **Deactivate** dialog box. **Expected:** the key shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls."
    - **An IAM role's sessions** ([Revoke IAM role temporary security credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)): open the [IAM console](https://console.aws.amazon.com/iam/); in the navigation pane, choose **Roles**, then the role's name (not its checkbox); on the role's **Summary** page, choose the **Revoke sessions** tab, then **Revoke active sessions**; in the dialog box, select the checkbox <!-- vale off -->**I acknowledge that I am revoking all active sessions for this role.**<!-- vale on --> and choose **Revoke active sessions**. **Expected:** IAM attaches the inline policy `AWSRevokeOlderSessions` to the role, which denies every session issued before then. This works for neither a service-linked role ("You cannot revoke the session for a service-linked role") nor a role IAM Identity Center created from a permission set, named `AWSReservedSSO_<permission set>_<id>` ("You can't edit roles in IAM that were created from IAM Identity Center permission sets").
    - **An `AWSReservedSSO_` role (an IAM Identity Center user):** block the user, as the "Fixes" section of [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md) sets out ("Unexplained", steps 1 to 9), the procedure [`aws-procedures.md`](aws-procedures.md#revoke-an-identity) also names.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when the refusals are not explained by a task under way.

## Related

[`AwsRootUserActivity.md`](AwsRootUserActivity.md); GuardDuty's findings in `#rl-security`.
