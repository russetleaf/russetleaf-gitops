# Runbook: AwsConsoleSignInWithoutMfa

- **Alert:** `AwsConsoleSignInWithoutMfa`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.3

## Summary

An IAM user signed in to the console successfully without MFA. People sign in through IAM Identity Center with security keys, and the project's IAM users have no console password, so the sign-in means a console password was set on an IAM user and is being used.

## Symptoms

`AwsConsoleSignInWithoutMfa` in `#rl-security`, naming the user, the account and the source address.

## Impact

Console access with a password alone: **SEV1** unless the operator made the sign-in.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#sign-in-to-grafana) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

1. **What the user did after signing in:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_userIdentity_arn="<the user>"
    ```

    **Expected:** nothing the operator did not plan. Look for `CreateLoginProfile` or `UpdateLoginProfile` before the sign-in (who set the password) and any change after it.
2. **Ask the operator** whether the sign-in was theirs.

## Likely causes

- A console password set on an IAM user by mistake, and used.
- Stolen IAM user credentials, after an attacker set a console password.

## Fixes

- **Any case** (risk low, reversible, console steps), in the alert's account (`account_id`), signed in with the `admin` permission set through the AWS access portal, `https://russetleaf.awsapps.com/start` (the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, its name and password, then a YubiKey touch; then the account's `admin` console link). **Expected:** the account menu shows the alert's account and `admin`. Then:
    1. **Delete the console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions** (which "attaches an inline policy to the IAM user that denies the user access to resources if their credentials are older than the time specified"), then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled". With the AWS CLI instead, after `aws sso login --sso-session russetleaf`, with the account's `admin` profile (russetleaf-onprem's, which holds the project's one IAM user, shown here): `aws iam delete-login-profile --profile rl-onprem-admin --user-name <user>`, then `aws iam get-login-profile --profile rl-onprem-admin --user-name <user>`. **Expected:** nothing from the first, then `NoSuchEntity` from the second. The CLI does not revoke the console sessions already open, so the console path is preferred.
    2. **Deactivate the user's access keys** when the sign-in was not the operator's ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): on the same **Security credentials** tab, in the **Access keys** section, open each key's **Actions** menu, choose **Deactivate**, and choose **Deactivate** in the **Deactivate** dialog box. **Expected:** each key shows **Inactive**. A key a workload uses (the russetleaf-onprem IAM user's) stops its access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    3. Follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, when the operator did not make the sign-in.

## Related

[`AwsConsoleAuthenticationFailures.md`](AwsConsoleAuthenticationFailures.md); [`AwsIamPolicyChanged.md`](AwsIamPolicyChanged.md).
