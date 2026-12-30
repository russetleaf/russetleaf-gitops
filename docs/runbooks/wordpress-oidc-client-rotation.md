# Runbook: WordPress Google client secret rotation

- **Alert:** none (a runbook for a situation, not an alert)
- **Severity:** warning
- **Components:** the Google OAuth client `rl-onprem-wordpress` in the Google Cloud project `russetleaf`, the Secrets Manager secret `rl/onprem/wordpress/oidc-client`, the ExternalSecret and Secret `wordpress-oidc-client` in `wordpress`, the WordPress Deployment
- **Related decisions:** [ADR 1008](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1008-google-sign-in-for-admins/), [ADR 1059](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1059-google-workspace-identity/)

> [!WARNING]
> Draft, built ahead of Phase 1 step 5.8 ([spec](https://docs.russetleaf.dev/specs/phase-1/5.8-google-sign-in/)). The Google Cloud console's click path and the commands are not yet checked by the verifier against Google's, AWS's and External Secrets' documentation, nor rehearsed on staging; both happen in step 5.8 before it is used. This runbook is outside the step until the operator answers (5.8 spec line 51: "Pending the operator (scope, added 2026-12-29)").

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

1. **Add a new secret to the client** (risk low, reversible: delete the new secret). In the [Google Cloud console](https://console.cloud.google.com/), signed in as the operator's Workspace account, with the project `russetleaf` selected: **Navigation menu** > **Google Auth Platform** > **Clients** > `rl-onprem-wordpress` > **Add Secret**. Google shows the new secret once: save it at once as the password of the Bitwarden item `Google Workspace russetleaf - rl-onprem-wordpress OAuth client` (the app's **Save** button), which keeps the old value in the item's password history. Then check the item as in Check 3. Expected: the client's page lists two enabled secrets.
2. **Store it in Secrets Manager** (risk low, reversible: put the old value back from Bitwarden's history), in the operator's own terminal, so the value never passes through a coding agent's session. First check that Bitwarden is unlocked in this terminal, with the project's CLI data folder:

    ```bash
    export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
    [ "$(bw status | jq -r .status)" = unlocked ] && echo "Bitwarden unlocked" || echo "Bitwarden LOCKED"
    ```

    Only if it prints `Bitwarden LOCKED`, unlock it in a block of its own; `bw unlock` prompts for the Bitwarden master password, from memory:

    ```bash
    export BW_SESSION="$(bw unlock --raw)"
    ```

    Then sign in to AWS. The profile `rl-shared-admin` is the account russetleaf-shared-services with the permission set `admin`, through the AWS access portal (its address is in the Bitwarden item `AWS Identity Center russetleaf - operator login`). Check for an open session first:

    ```bash
    aws sts get-caller-identity --profile rl-shared-admin --query Arn --output text | cut -d/ -f2
    ```

    Expected: a role name beginning with `AWSReservedSSO_admin_`. If it prints an error instead, run `aws sso login --sso-session russetleaf` and the same check again. The portal asks, in order, for the IAM Identity Center user's name and then its password, both from the Bitwarden item `AWS Identity Center russetleaf - operator login`, then for a YubiKey touch, then for approval of the client whose name begins with `botocore-client-`. Then store the value:

    ```bash
    jq -n --arg id "$(bw get username 'Google Workspace russetleaf - rl-onprem-wordpress OAuth client')" \
      --arg secret "$(bw get password 'Google Workspace russetleaf - rl-onprem-wordpress OAuth client')" \
      '{client_id: $id, client_secret: $secret}' \
      | aws secretsmanager put-secret-value --profile rl-shared-admin --region us-east-1 \
        --secret-id rl/onprem/wordpress/oidc-client --secret-string file:///dev/stdin --query Name --output text
    ```

    Expected: `rl/onprem/wordpress/oidc-client`. Not documented: the AWS CLI documents `file://` for reading a parameter from a file, but not `/dev/stdin` as that file; the rehearsal confirms it.

3. **Sync it into the cluster** (risk low, command): `kubectl -n wordpress annotate externalsecret wordpress-oidc-client force-sync="$(date +%s)" --overwrite`, then Check 2. The chart mounts the Secret as files in a volume (not with `subPath`), and `wp-config.php` reads them on every request. Kubernetes updates such files once the kubelet next syncs the pod, after its sync period and its cache's delay, so the new secret reaches the pods without a restart, usually within a minute or two. A value passed as an environment variable would need the pods restarted; the client's ID and secret are not passed that way.
4. **Test it:** sign in at `https://russetleaf.dev/wp-admin/` in a private browser window. Cloudflare Access sends the browser to Google. Google asks, in order, for the Workspace account's address and then its password, both from the Bitwarden item `Google Workspace russetleaf - operator login`, then for a YubiKey touch. Expected: the WordPress dashboard, with no WordPress password prompt.
5. **Disable the old secret, and check it is refused** (risk low, reversible: enable it again). In the same client's page, select **Disable** beside the old secret. Expected: the old secret is shown as disabled. Then check, in the same terminal, that Google refuses the old secret and accepts the new one. Each request sends the secret on standard input, never on the command line; the old value comes from the item's password history:

    ```bash
    item='Google Workspace russetleaf - rl-onprem-wordpress OAuth client'
    id="$(bw get username "${item}")"
    for which in old new; do
      if [ "${which}" = old ]; then secret="$(bw get item "${item}" | jq -r '.passwordHistory[0].password')"; else secret="$(bw get password "${item}")"; fi
      printf 'client_id=%s&client_secret=%s&grant_type=client_credentials' "${id}" "${secret}" \
        | curl -sS https://oauth2.googleapis.com/token --data @- | jq -r --arg which "${which}" '"\($which): \(.error)"'
    done
    unset secret
    ```

    Expected: `old: invalid_client`, and `new:` with any other error (the client has no use for this grant, but it was recognized). Not documented: Google's error codes for this request; the rehearsal confirms them. Then sign in again as in step 4.
6. **Delete the old secret** (not reversible). In the same client's page, select the delete icon beside the disabled secret. Google documents no confirmation dialog for this. If one appears, select its button that deletes the secret, and record that button's label here. Expected: the client lists only the new secret. For a leak, do steps 5 and 6 straight after step 4, and treat any sign-in error as the admin access runbook ([`wordpress-admin-access.md`](wordpress-admin-access.md)) does.

## Escalation

If the leak came with signs of misuse (an unknown administrator, changed content, sign-ins the operator did not make), declare a **SEV2** and follow the incident response runbook ([`incident-response.md`](incident-response.md)) and the credential leak runbook (`https://docs.russetleaf.dev/runbooks/credential-leak/`).

## Related

[`wordpress-admin-access.md`](wordpress-admin-access.md), the [runbook index](https://docs.russetleaf.dev/runbooks/).
