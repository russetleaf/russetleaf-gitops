# Runbook: AwsConsoleSignInWithoutMfa

- **Alert:** `AwsConsoleSignInWithoutMfa`
- **Severity:** warning
- **Components:** CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; Security Hub CSPM control CloudWatch.3

## Summary

An IAM user signed in to the console successfully without MFA. People sign in through IAM Identity Center with security keys, and the project's IAM users have no console password, so the sign-in means a console password was set on an IAM user and is being used.

## Symptoms

`AwsConsoleSignInWithoutMfa` in `#rl-security`, naming the user, the account and the source address.

## Impact

Console access with a password alone: **SEV1** unless the operator made the sign-in.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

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

- **Any case** (risk low, reversible): delete the user's console password (**IAM**, **Users**, the user, **Security credentials**, **Console sign-in**, **Manage console access**, **Disable**), deactivate its access keys if the sign-in was not the operator's, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, when the operator did not make the sign-in.

## Related

[`AwsConsoleAuthenticationFailures.md`](AwsConsoleAuthenticationFailures.md); [`AwsIamPolicyChanged.md`](AwsIamPolicyChanged.md).
