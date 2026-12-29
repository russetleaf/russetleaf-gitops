# Runbook: WordPress Google client secret rotation

- **Alert:** none (a runbook for a situation, not an alert)
- **Severity:** warning
- **Components:** the Google OAuth client `rl-onprem-wordpress` in the Google Cloud project `russetleaf`, the Secrets Manager secret `rl/onprem/wordpress/oidc-client`, the ExternalSecret and Secret `wordpress-oidc-client` in `wordpress`, the WordPress Deployment
- **Related decisions:** [ADR 1008](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1008-google-sign-in-for-admins/), [ADR 1059](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1059-google-workspace-identity/)

> [!WARNING]
> Draft, built ahead of Phase 1 step 5.8 ([spec](https://docs.russetleaf.dev/specs/phase-1/5.8-google-sign-in/)). The Google Cloud console's click path and the commands are not yet checked by the verifier against Google's, AWS's and External Secrets' documentation, nor rehearsed on staging; both happen in step 5.8 before it is used.

## Summary

The client secret of the OAuth client WordPress signs admins in with is replaced: yearly, as the credential leak runbook's inventory sets (`https://docs.russetleaf.dev/runbooks/credential-leak/`), or at once when it may have leaked. A new secret is added to the client beside the old one, stored in Secrets Manager, synced into the cluster and tested, and only then is the old one disabled and deleted, so admin sign-in never stops.

## Symptoms

The yearly reminder, a suspected leak of the secret (in a log, a commit, a pasted output), or sign-in failing with an `invalid_client` error after the secret was changed in Google without the steps below.

## Impact

None while the old secret still works. If the old secret is deleted before the new one is synced, admin sign-in stops until it is (the site keeps serving): **SEV3**. A leaked secret alone does not let anyone in, since Google signs in only russetleaf.dev accounts with their security keys and the allow-list still applies, but it is replaced the same day: **SEV3**, or **SEV2** with signs of misuse.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Every check is read-only.

1. **The secret in Secrets Manager:** `aws secretsmanager describe-secret --profile rl-shared-admin --region us-east-1 --secret-id rl/onprem/wordpress/oidc-client --query '{Name:Name,LastChanged:LastChangedDate}'`. Expected: the name and the date of the last rotation.
2. **The sync into the cluster:** `kubectl -n wordpress get externalsecret wordpress-oidc-client`. Expected: `SecretSynced`, `Ready` `True`.
3. **The Bitwarden item:** `Google Workspace russetleaf - rl-onprem-wordpress OAuth client` found by its exact name, with its username (the client ID) and password (the secret) `set`, as in the account sign-in guide's check of a new Bitwarden item (`https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#checking-a-new-bitwarden-item`).

## Likely causes

- **The yearly rotation** is due.
- **A leak:** the secret was printed, pasted or committed; or a person or device that held it is no longer trusted.

## Fixes

1. **Add a new secret to the client** (risk low, reversible: delete the new secret). In the [Google Cloud console](https://console.cloud.google.com/), with the project `russetleaf` selected: **Google Auth Platform** > **Clients** > `rl-onprem-wordpress` > **Add secret**. Google shows the new secret once: save it at once as the password of the Bitwarden item `Google Workspace russetleaf - rl-onprem-wordpress OAuth client`, keeping the old value in the item's password history, and check the item as in Check 3. The client now has two enabled secrets.
2. **Store it in Secrets Manager** (risk low, reversible: put the old value back from Bitwarden's history), in the operator's own terminal, with Bitwarden unlocked there, so the value never passes through a coding agent's session:

    ```bash
    jq -n --arg id "$(bw get username 'Google Workspace russetleaf - rl-onprem-wordpress OAuth client')" \
      --arg secret "$(bw get password 'Google Workspace russetleaf - rl-onprem-wordpress OAuth client')" \
      '{client_id: $id, client_secret: $secret}' \
      | aws secretsmanager put-secret-value --profile rl-shared-admin --region us-east-1 \
        --secret-id rl/onprem/wordpress/oidc-client --secret-string file:///dev/stdin --query Name --output text
    ```

    Expected: `rl/onprem/wordpress/oidc-client`.

3. **Sync it into the cluster** (risk low, command): `kubectl -n wordpress annotate externalsecret wordpress-oidc-client force-sync="$(date +%s)" --overwrite`, then Check 2. The Deployment mounts the Secret as files and WordPress reads them on every request, so the pods take the new secret within about a minute, with no restart.
4. **Test it:** sign in at `https://russetleaf.dev/wp-admin/` in a private browser window with the admin's Workspace account. Expected: the dashboard, with no password prompt.
5. **Disable, then delete the old secret** (risk low; deleting is not reversible): in the same client, the old secret > **Disable**; sign in again as in step 4; then the old secret > **Delete**. For a leak, do this at once after step 4, and treat any sign-in error as the admin access runbook's ([`wordpress-admin-access.md`](wordpress-admin-access.md)).

## Escalation

If the leak came with signs of misuse (an unknown administrator, changed content, sign-ins the operator did not make), declare a **SEV2** and follow the incident response runbook ([`incident-response.md`](incident-response.md)) and the credential leak runbook (`https://docs.russetleaf.dev/runbooks/credential-leak/`).

## Related

[`wordpress-admin-access.md`](wordpress-admin-access.md), the [runbook index](https://docs.russetleaf.dev/runbooks/).
