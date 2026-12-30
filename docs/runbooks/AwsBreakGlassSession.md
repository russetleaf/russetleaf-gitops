# Runbook: AwsBreakGlassSession

- **Alert:** `AwsBreakGlassSession`
- **Severity:** warning
- **Components:** IAM Identity Center, CloudTrail, EventBridge and Firehose `rl-org-security-events` (Security Tooling), Alloy in `logging-aws`, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1; the step 2.1b spec, decision 8

## Summary

A session of the break-glass permission set's role started (`AssumeRoleWithSAML` for a role named `AWSReservedSSO_break-glass_<id>`), in the console or the CLI. Step 2.1b's EventBridge alert covers the break-glass console sign-ins; this alert covers every session, the CLI ones included.

## Symptoms

`AwsBreakGlassSession` in `#rl-security`, naming the user, the account and the source address.

## Impact

Full administrator access to the account: **SEV1** unless the operator started it for a recorded test or an incident.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **What the session did:** the session's calls carry the role's name in their identity.

    ```logql
    {job="aws-cloudtrail"} | json | detail_userIdentity_arn=~".*AWSReservedSSO_break-glass_.*"
    ```

    **Expected:** the calls of the recorded test or incident, from the operator's address.
2. **Ask the operator** whether a break-glass test or an incident is under way.

## Likely causes

- The break-glass test, recorded beforehand.
- An incident in which IAM Identity Center's normal access failed.
- A stolen break-glass credential.

## Fixes

- **A test or an incident:** none; note the alert in its record (risk none).
- **Unexplained** (risk medium, reversible): the role `AWSReservedSSO_break-glass_<id>` is one IAM Identity Center owns, so its sessions are not revoked in the IAM console; AWS's procedure blocks the user's active role sessions with a Deny policy on the user's ID, then ends the user's access in IAM Identity Center ([Revoke user access](https://docs.aws.amazon.com/singlesignon/latest/userguide/revoke-user-permissions.html); [Use a Deny policy to revoke active user permissions](https://docs.aws.amazon.com/singlesignon/latest/userguide/prereqs-revoking-user-permissions.html)). In the management account, in this order:
    1. **Find the user's ID:** in the [IAM Identity Center console](https://console.aws.amazon.com/singlesignon), **Users**, search for the user by name, expand **General information** and copy the **User ID**.
    2. **Block the user's active sessions:** in the [AWS Organizations console](https://console.aws.amazon.com/organizations/v2), on the **Service control policies** page, choose **Create policy**; enter the **Policy name** `DenyRevokedIdentityCenterUsers`; in the JSON editor, enter the policy below with the user's ID; choose **Create policy**. Then choose the policy's name, and on the **Targets** tab choose **Attach**, choose the radio button next to the organization's root, and choose **Attach policy** ([creating](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_create.html#create-an-scp) and [attaching](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_attach.html) an SCP). **Expected:** the policy is listed on the **Targets** tab; "The policy change takes effect immediately". A service control policy does not limit the management account's own roles; for a session in the management account, AWS's alternative is the same Deny statement in the inline policy of the permission set.

        ```json
        {
          "Version": "2012-10-17",
          "Statement": [
            {
              "Effect": "Deny",
              "Action": ["*"],
              "Resource": "*",
              "Condition": {
                "StringEquals": { "identitystore:userId": "<user ID>" }
              }
            }
          ]
        }
        ```

    3. **Remove the user's assignments:** remove the user's assignment to the `break-glass` permission set, and every other direct assignment and group membership, in IAM Identity Center.
    4. **End the access portal session:** in the IAM Identity Center console, **Users**, the user, the **Active sessions** tab; select the check boxes next to the sessions and choose **Delete session**. Do this before the next step: once the user is disabled, the console can no longer stop the session.
    5. **Disable the user:** **Users**, the user, expand **General information** and choose **Disable user access**.
    6. **Keep the Deny policy for at least 12 hours,** until the role sessions already issued expire, then detach and delete it.

    Then follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV1, when the operator did not start the session.

## Related

[`AwsRootUserActivity.md`](AwsRootUserActivity.md); [`AwsIamPolicyChanged.md`](AwsIamPolicyChanged.md).
