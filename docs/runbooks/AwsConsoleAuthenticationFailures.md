# Runbook: AwsConsoleAuthenticationFailures

- **Alert:** `AwsConsoleAuthenticationFailures`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.6

## Summary

A console sign-in failed with `Failed authentication`: a wrong password for a root user or an IAM user. One failure is usually a mistyped password; several, or failures from an address the project does not use, are password guessing.

## Symptoms

`AwsConsoleAuthenticationFailures` in `#rl-security`, naming the identity, the account and the source address.

## Impact

None while the password and the MFA device hold: **SEV3** for a mistyped password, **SEV2** for guessing.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

1. **The failures and successes for the account in the last day:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_eventName="ConsoleLogin" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** a failure followed by the operator's successful sign-in from the same address (`detail_sourceIPAddress`). Repeated failures, or failures from other addresses, are guessing; a success from such an address is a compromise.
2. **Ask the operator** whether they signed in to that account at that time.

## Likely causes

- A mistyped password.
- Password guessing against a root email address found in public.

## Fixes

- **A mistyped password:** none (risk none).
- **Guessing** (risk low, reversible, console steps), in this order:
    1. **Check the MFA devices,** read-only. For the management account's root user, sign in as root (a member account's root user is handled with the operator, as for any unplanned root use, in [`AwsRootUserActivity.md`](AwsRootUserActivity.md)): open `https://console.aws.amazon.com/`, choose **Root user**, enter the **Username** of the Bitwarden item `AWS russetleaf-management - root login` under **Root user email address**, choose **Next**, enter the item's **Password**, choose **Sign in**, and touch the YubiKey the browser asks for (`yubikey-primary` or `yubikey-backup`); then choose the account name on the right of the navigation bar, then **Security credentials**. For an IAM user, sign in to its account with `read-only` through the AWS access portal, `https://russetleaf.awsapps.com/start` (the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then the account's `read-only` console link), open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users**, the user's name, and the **Security credentials** tab. **Expected:** under **Multi-factor authentication (MFA)**, the devices `yubikey-primary` and `yubikey-backup` only, both security keys, and no authenticator app. Any other device is an attacker's: the case is a compromise, so follow the six steps of the "Unexplained" fix of [`AwsRootUserActivity.md`](AwsRootUserActivity.md) for a root user, or, for an IAM user, revoke it in its account, signed in with the `admin` permission set (the AWS access portal, `https://russetleaf.awsapps.com/start`, as the IAM Identity Center user in the Bitwarden item `AWS Identity Center russetleaf - operator login`, its name, then its password, then a YubiKey touch; then the account's `admin` console link; **Expected:** the account menu shows that account and `admin`):
        - **Its console password** ([Manage passwords for IAM users](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_passwords_admin-change-user.html)): open the [IAM console](https://console.aws.amazon.com/iam/), choose **Users** in the navigation pane, then the user's name; on the **Security credentials** tab, under **Console sign-in**, choose **Manage console access**; select **Revoke active console sessions**, then choose **Disable access**. **Expected:** "a status message informing you that console access has been disabled", and **Console sign-in** showing console access disabled.
        - **Its access keys** ([How an IAM administrator can manage IAM user access keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-keys-admin-managed.html)): on the same **Security credentials** tab, in the **Access keys** section, open the key's **Actions** menu and choose **Deactivate**; in the **Deactivate** dialog box, choose **Deactivate**. Repeat for the user's other key. **Expected:** each key's status shows **Inactive**; "After an access key is deactivated, it can no longer be used by API calls." A key the cluster or a workload uses (a russetleaf-onprem IAM user's) stops their access too: record which, since the fix that follows is a new key through the root module that owns the user (`envs/onprem`).
    2. **Rotate the root password,** if it may be known (a guess from an address the project does not use, repeated): signed in as root as in step 1, choose the account name, then **Security Credentials**; on the **Account** page, next to **Account settings**, choose **Edit** (the console asks to sign in again); on the **Update account settings** page, under **Password**, choose **Edit**; on the **Update your password** page, fill in **Current password** (copied from the item), **New password** and **Confirm new password** with a new [account password](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#generated-passwords-and-passphrases) (24 characters: `A-Z`, `a-z`, `0-9` and `!@#$%^&*`) generated in the same Bitwarden item, `AWS russetleaf-management - root login`, and saved there first; choose **Save changes** ([Change the password for the AWS account root user](https://docs.aws.amazon.com/IAM/latest/UserGuide/root-user-password.html)). **Expected:** the console returns to the account settings with no error. Then **check the item** ([check of a new Bitwarden item](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#checking-a-new-bitwarden-item)): searching Bitwarden for `AWS russetleaf-management - root login` finds exactly one item, its **Username** and **Password** filled, nothing revealed; it **works** when signing out and signing in as root with the password copied from the item, and a YubiKey, succeeds; and the **old password is refused**: a sign-in with it (from the item's **Password history**) fails with an error. An IAM user has no console password in this project; one found here is removed with step 1's **Its console password** item, signed in with the `admin` permission set as that step gives it. <!-- style: allow -->
    3. **Watch** for [`AwsRootUserActivity`](AwsRootUserActivity.md) and further `AwsConsoleAuthenticationFailures` alerts for the same account over the next day.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2, when the failures are not the operator's; SEV1 if a success from the same address follows.

## Related

[`AwsRootUserActivity.md`](AwsRootUserActivity.md); [`AwsConsoleSignInWithoutMfa.md`](AwsConsoleSignInWithoutMfa.md).
