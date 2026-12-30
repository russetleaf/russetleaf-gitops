# Runbook: WordPress admin access lost

- **Alert:** none (a runbook for a situation, not an alert)
- **Severity:** warning
- **Components:** the WordPress Deployment, CronJob and first-run Job in `wordpress`, the plugin OpenID Connect Generic Client, the must-use plugin `oidc-admins`, the Cloudflare Access application for `/wp-admin` and `/wp-login.php`, Google Workspace
- **Related decisions:** [ADR 1008](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1008-google-sign-in-for-admins/), [ADR 1059](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1059-google-workspace-identity/)

> [!WARNING]
> Draft, built ahead of Phase 1 step 5.8 ([spec](https://docs.russetleaf.dev/specs/phase-1/5.8-google-sign-in/)). Its commands are not yet checked by the verifier against the vendors' documentation, nor rehearsed on staging; both happen in step 5.8 before it is used.
>
> **Pending 5.8 decision 5:** whether OpenID Connect creates accounts at a first sign-in is decision 5 of the step 5.8 spec, pending the operator (recommendation B: creation off, accounts made beforehand with `wp-cli`). Every passage below marked "(pending 5.8 decision 5)" assumes that creation is on, as the draft was first written, and changes with the answer.

## Summary

No one can sign in to WordPress's admin area. Admins sign in only with their Google Workspace accounts through OpenID Connect, and only addresses on the allow-list (`oidc.allowedEmails`) get in; password logins for people stay off. Access is recovered with `wp-cli` in a one-off Job from the WordPress image, never by turning password logins back on.

## Symptoms

- `/wp-admin/` sends the browser to Google, and back to `/wp-login.php` with `login-error=` in the address and one of these messages: "This account is not allowed to sign in to this site." (from the must-use plugin `oidc-admins`: the account is not on the allow-list, its address is not verified, or it is outside the Workspace domain); "Can not authorize." (from OpenID Connect Generic Client: an account was not allowed to be created, by `oidc-admins` or, if creation is turned off, by the setting itself; pending 5.8 decision 5); "Your login could not be linked to an existing account. Contact the site administrator." (from OpenID Connect Generic Client: an existing account could not be linked); or another of the plugin's errors.
- (Pending 5.8 decision 5: only while creation is on.) The admin signs in but sees only the profile page: the plugin created a new account with the default role, instead of linking the existing administrator.
- Google's sign-in page fails, or Cloudflare Access refuses the account before WordPress is reached.

## Impact

The public site keeps serving; only content changes and administration stop. **SEV3**; **SEV2** if an urgent change (taking down content, a security setting) cannot wait for Google, or if the cause may be an account compromise.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Every check is read-only.

1. **The cluster and the objects:** `kubectl config current-context`, then `kubectl -n wordpress get deployment/wordpress cronjob/wordpress-cron`. Expected: the on-premises context, the Deployment with its replicas ready, the CronJob present.
2. **The edge:** `curl -sS -o /dev/null -w '%{http_code} %{redirect_url}\n' https://russetleaf.dev/wp-admin/`. Expected: `302` to the team's `cloudflareaccess.com` sign-in page. A `200` or a WordPress redirect means the Access application is missing (a security problem: go to Escalation).
3. **The sign-in settings the pods have:** `kubectl -n wordpress exec deploy/wordpress -c wordpress -- printenv RL_OIDC_ALLOWED_EMAILS RL_OIDC_HOSTED_DOMAIN WORDPRESS_OIDC_ISSUER`. Expected: the admins' addresses, `russetleaf.dev` and `https://accounts.google.com`.
4. **The Secret with the Google client:** `kubectl -n wordpress get externalsecret wordpress-oidc-client` and `kubectl -n wordpress get secret wordpress-oidc-client -o jsonpath='{.data}' | jq 'keys'`. Expected: the ExternalSecret `SecretSynced`, and the keys `client_id` and `client_secret` only (never print the values).
5. **The administrators WordPress has:** a one-off Job from the CronJob's pod template (the same image, settings and mounts), running `wp user list`; its output holds no secret:

    ```bash
    job="wordpress-admin-access-$(date -u +%Y%m%d%H%M)"
    kubectl -n wordpress create job "${job}" --from=cronjob/wordpress-cron --dry-run=client -o json \
      | jq '.spec.template.spec.containers[0].command = ["wp", "user", "list", "--fields=ID,user_login,user_email,roles,user_registered"] | del(.spec.template.spec.containers[0].args)' \
      | kubectl apply -f -
    kubectl -n wordpress wait --for=condition=complete --timeout=120s "job/${job}"
    kubectl -n wordpress logs "job/${job}"
    kubectl -n wordpress delete job "${job}"
    ```

    Expected: the administrator `rl-admin` with the role `administrator`, and the address it was installed with. A second account with the admin's Google address and the role `subscriber` means the plugin created it instead of linking (the second cause below; pending 5.8 decision 5, since with creation off no such account can appear).

6. **Google:** the [Google Workspace Status Dashboard](https://www.google.com/appsstatus/dashboard/) for an outage of Google sign-in.
7. **The network policy:** `kubectl -n wordpress get ciliumnetworkpolicy wordpress -o yaml | grep -A6 toFQDNs`. Expected: `accounts.google.com`, `oauth2.googleapis.com`, `openidconnect.googleapis.com` and `www.googleapis.com` on 443. Hubble shows drops to them with `hubble observe --namespace wordpress --verdict DROPPED`.

## Likely causes

- **The address is not on the allow-list,** or the overlay's `oidc.allowedEmails` or `oidc.hostedDomain` has a typing error.
- **The administrator was not linked:** the plugin links an existing account only when its address equals the Google Account's verified address; the first-run Job installs `rl-admin` with the address in `install.adminEmail` (a Google group), so the first Google sign-in creates a new account with the default role instead (pending 5.8 decision 5: with creation off, the sign-in is refused with "Can not authorize." instead, and the fix is the same address change).
- **Google is down,** or the OAuth client `rl-onprem-wordpress` was deleted, disabled or its secret changed without the Secrets Manager secret `rl/onprem/wordpress/oidc-client` being updated (see [`wordpress-oidc-client-rotation.md`](wordpress-oidc-client-rotation.md)).
- **The network policy** lacks one of Google's hostnames, so the token or key request from the pod times out.
- **Cloudflare Access** refuses the account (its policy), before WordPress is reached.

## Fixes

Every fix below is a **command** run as a one-off Job like Check 5, with only the `command` changed, unless it says otherwise; each is recorded in the incident thread. None turns password logins on.

- **Link the administrator to the admin's Google address** (risk low, reversible: set the old address back). When Check 5 shows a `subscriber` account with the admin's Google address (pending 5.8 decision 5: possible only while creation is on), delete it first, since it holds the link to the Google identity (it has no posts): command `["wp", "user", "delete", "<subscriber ID>", "--yes"]`. Then set the administrator's address to the Google Account's: `["wp", "user", "update", "<administrator ID>", "--user_email=<name>@russetleaf.dev"]`. The next sign-in links the account by its verified address. Check with Check 5 again, then sign in.
- **Correct the allow-list** (risk low, reversible, **Git change**): fix `oidc.allowedEmails` or `oidc.hostedDomain` in the site's values in this repository; Argo CD rolls the pods.
- **Correct the network policy or the client secret** (risk low, reversible): a Git change to the chart's values for the policy; for the client, [`wordpress-oidc-client-rotation.md`](wordpress-oidc-client-rotation.md).
- **An urgent change while Google is down** (risk medium): make it with `wp-cli` in a one-off Job, such as `["wp", "post", "update", "<ID>", "--post_status=draft"]` to take a post down, or `["wp", "option", "update", "<option>", "<value>"]`. A script that needs the REST API gets an application password with `wp user application-password create <user ID> <name> --porcelain`, run with `kubectl -n wordpress exec deploy/wordpress -c wordpress --` and never in a Job, since a Job's log reaches Loki and the command prints the password; save it in Bitwarden at once and revoke it with `wp user application-password delete <user ID> <uuid>` when the outage ends.

## Before step 5.8: the interim password

Until Google sign-in is built (step 5.8), the first-run Job installs `rl-admin` with a generated password that nobody is shown ([step 5.2 spec](https://docs.russetleaf.dev/specs/phase-1/5.2-wordpress-deployment/), "First run"). To sign in, the operator sets a temporary password in an interactive session, never on the command line and never in a Job, whose log reaches Loki:

```bash
kubectl -n wordpress exec -it deploy/wordpress -c wordpress -- wp user update rl-admin --prompt=user_pass
```

WP-CLI prompts for `user_pass`: enter an **Account password** generated as the account sign-in guide's table of generated passwords and passphrases sets (`https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#generated-passwords-and-passphrases`). Expected: `Success: Updated user <ID>.`, the administrator's ID. The password is used for that one sign-in and is not saved in Bitwarden, so there is no item to check. Afterwards, replace it with a random one nobody keeps by running the same command and entering a newly generated password that is not recorded. Step 5.8 removes this procedure once password logins for people are turned off.

## Escalation

Declare a **SEV2** and follow the incident response runbook ([`incident-response.md`](incident-response.md)) when Check 2 shows `/wp-admin/` reachable without Access, when Check 5 lists an administrator nobody created, or when an urgent change cannot be made with the fixes above. For a lost Google Workspace account, use the lost access runbook (`https://docs.russetleaf.dev/runbooks/lost-access/`) and Google's account recovery.

## Related

[`wordpress-oidc-client-rotation.md`](wordpress-oidc-client-rotation.md), [`SiteDown.md`](SiteDown.md), the [runbook index](https://docs.russetleaf.dev/runbooks/).
