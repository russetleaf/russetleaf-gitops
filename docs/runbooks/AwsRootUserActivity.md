# Runbook: AwsRootUserActivity

- **Alert:** `AwsRootUserActivity`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling; the name is PENDING on the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/)'s decision 4, the naming rule), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.1

## Summary

A root user signed in or made a call, other than AWS acting for it (`invokedBy`) or an AWS service event. The root users are used only for the few tasks that need them, recorded beforehand, so any other use is a possible account takeover. The management account's root sign-ins also reach `#rl-critical` through step 2.1b's EventBridge alert.

## Symptoms

`AwsRootUserActivity` in `#rl-security`, naming the account, the call and the source address.

## Impact

The root user can do anything in its account, including closing it: **SEV1** if the use is not the operator's, **SEV3** for a recorded task.

## Checks

Queries run in Grafana's organization **Security**, signed in as [`aws-procedures.md`](aws-procedures.md#grafana-sign-in) sets out: open `https://monitoring.russetleaf.dev`; at Cloudflare Access, enter the operator's Workspace address (the **Username** of the Bitwarden item `Google Workspace russetleaf - operator login`), choose **Send login code**, enter the code emailed from `noreply@notify.cloudflare.com` and choose **Sign in**; sign in to Grafana as `admin` with the password copied from the Bitwarden item `rl-onprem - Grafana admin login`; switch to the organization **Security** with the organization switcher at the top of the menu, open **Explore** and choose the data source **Loki**. **Expected:** the switcher shows **Security** and **Loki** is selected.

1. **Every root call in the last hour:**

    ```logql
    {job="aws-cloudtrail"} | json | detail_userIdentity_type="Root" | detail_recipientAccountId="<the account>"
    ```

    **Expected:** the calls of the recorded task only, from the operator's address. `detail_eventName` and `detail_sourceIPAddress` show what was done and from where.
2. **Ask the operator** whether a root task was planned for that account and time (the root sign-in check, an account closure, a support case that needs root).

## Likely causes

- A recorded root task.
- AWS's own sign-in check of a root user's MFA device.
- Stolen root credentials.

## Fixes

- **A recorded task:** none; note the alert in the task's record (risk none).
- **Unexplained** (risk high, the steps are reversible except a deletion the attacker made; console steps, root only, since none of them can be done as an IAM role), for the management account's root user, in this order:
    1. **Sign in as root:** open `https://console.aws.amazon.com/`, choose **Root user**, enter the **Username** of the Bitwarden item `AWS russetleaf-management - root login` under **Root user email address**, choose **Next**, enter the item's **Password** and choose **Sign in**, then touch the YubiKey the browser asks for (`yubikey-primary` or `yubikey-backup`). **Expected:** the console opens, and the account menu at the top right shows `russetleaf-management` and the root user. If the password is refused, the attacker has changed it: on the sign-in page, choose **Forgot password?** and reset it from the root email address ([Reset a lost or forgotten root user password](https://docs.aws.amazon.com/IAM/latest/UserGuide/reset-root-password.html)), then go on. If MFA is refused (the attacker has removed both YubiKeys from the account, or both are lost), recover with the alternative factors, as the [AWS management account setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/aws-management-account/#if-something-goes-wrong) ("Lost both YubiKeys") sets them out: on the root sign-in page, choose **Troubleshoot MFA**, then **Sign in using alternative factors**. AWS sends a link to the root email address, then calls the phone number on the account. There are no recovery codes, which is why the root email address and the phone number are kept current in the break-glass kit. **Expected:** the email from AWS in the root email group's mailbox (the operator's Workspace mailbox), whose link leads to the call to the account's phone number, and then the console, signed in as root. If neither the email nor the call works (an attacker may have changed both), contact AWS Support, and declare the incident SEV1 at once.
    2. **Change the root password** ([Change the password for the AWS account root user](https://docs.aws.amazon.com/IAM/latest/UserGuide/root-user-password.html)): choose the account name in the upper right corner, then **Security Credentials**; on the **Account** page, next to **Account settings**, choose **Edit** (the console asks to sign in again); on the **Update account settings** page, under **Password**, choose **Edit**; on the **Update your password** page, fill in **Current password**, **New password** and **Confirm new password**, the new one an [account password](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#generated-passwords-and-passphrases) (24 characters: `A-Z`, `a-z`, `0-9` and `!@#$%^&*`) generated in the Bitwarden item `AWS russetleaf-management - root login` and saved there first; choose **Save changes**. **Expected:** the account settings again, with no error. Then **check the item** ([check of a new Bitwarden item](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#checking-a-new-bitwarden-item)): searching Bitwarden for `AWS russetleaf-management - root login` finds exactly one item, its **Username** and **Password** filled, nothing revealed; it **works** when a sign-out and a root sign-in with the password copied from the item, and a YubiKey, succeed; and the **old password is refused**: a sign-in with it (the item's **Password history**) fails. <!-- style: allow -->
    3. **Remove the attacker's MFA devices** ([Deactivate an MFA device](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_disable.html)): choose the account name, then **Security credentials**; if necessary, choose **Continue to Security credentials**; in the **Multi-factor authentication (MFA)** section, for each device other than `yubikey-primary` and `yubikey-backup`, choose the radio button next to it and choose **Remove**, then **Remove**. **Expected:** only `yubikey-primary` and `yubikey-backup` are listed, and the root email address receives AWS's message that a device was deactivated, from `@amazon.com` or `@aws.amazon.com`, for each one removed.
    4. **Delete any root access key** ([Delete access keys for the root user](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_root-user_manage_delete-key.html)): on the same page, in the **Access keys** section, select the key, choose **Actions**, then **Delete**; in the **Delete <access key ID>** dialog box, choose **Deactivate**, enter the access key ID, and choose **Delete**. **Expected:** the **Access keys** section is empty, as the account always keeps it.
    5. **Check the alternate contacts and the root email address** on the **Account** page (choose the account name, then **Account**): the email address, the phone number and the **Alternate contacts** are still the operator's and the account's group address. **Expected:** unchanged; a change is the attacker's, and is put back with **Edit** and **Update** (the contacts are managed by `envs/org`, whose next plan shows any difference).
    6. Follow [`incident-response.md`](incident-response.md). For a member account's root user, these steps do not apply as written: how its root is reached and secured is brought to the operator during the incident.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, whenever the operator did not make the calls. CloudTrail's authoritative copy is in the organization trail's bucket in Log Archive.

## Related

[`AwsConsoleAuthenticationFailures.md`](AwsConsoleAuthenticationFailures.md); [`AwsBreakGlassSession.md`](AwsBreakGlassSession.md); the security overview dashboard in Grafana's organization **Security**.
