# Runbook: TunnelDown

- **Alert:** `TunnelDown` (critical); `CloudflaredConnectionsLow` (warning, below)
- **Severity:** critical
- **Components:** cloudflared, the Cloudflare Tunnel `rl-onprem`
- **Related decisions:** [ADR 1044](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1044-cilium-gateway-api/)

## Summary

No cloudflared replica has been ready for 2 minutes, so the tunnel has no connector and Cloudflare cannot reach the cluster.

## Symptoms

`TunnelDown` in `#rl-critical` and `#rl-onprem-alerts`; `https://russetleaf.dev` answers with Cloudflare's error 530; Better Stack's uptime check alerts.

## Impact

The site and the admin hostnames are unreachable: **SEV1**.

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **The pods:**

    ```bash
    kubectl -n cloudflared get pods -o wide
    kubectl -n cloudflared logs deploy/cloudflared --tail=30
    ```

    **Expected:** two `cloudflared` pods; while the alert fires, none is `1/1` `Running`. The log shows why: an invalid token (`Provided Tunnel token is not valid`), no route to Cloudflare (timeouts to port 7844), or a crash.

2. **The token's Secret exists and is synced:** `kubectl -n cloudflared get externalsecret cloudflared-tunnel-token` shows `SecretSynced` and `READY` `True`, and `kubectl -n cloudflared get secret cloudflared-tunnel-token` lists the Secret. The `ExternalSecret` writes it from the Secrets Manager entry `rl/onprem/cloudflared/tunnel-token`, which OpenTofu keeps current; `SecretSyncedError` means External Secrets cannot read the entry (`kubectl -n cloudflared describe externalsecret cloudflared-tunnel-token` gives the reason; the store's own key is checked as in the [credential leak runbook's External Secrets bootstrap key fix](https://docs.russetleaf.dev/runbooks/credential-leak/#external-secrets-bootstrap-key)).

    **Expected:** the `ExternalSecret` `SecretSynced` with `READY` `True`, and the Secret listed. `SecretSyncedError` means External Secrets cannot read the entry, so a forced sync does not help: fix the cause that `describe` gives first. The Secret is `NotFound` only in two cases, since the `ExternalSecret` owns it (`creationPolicy: Owner`) and writes it on its first successful sync: the `ExternalSecret` has never synced (`SecretSyncedError` since it was created, fixed as above), or the `ExternalSecret` is itself `NotFound`, because it was deleted (which deletes the Secret with it) or the Argo CD Application `cloudflared` has not synced it. In the second case, `kubectl -n argocd get application cloudflared` shows the Application's `SYNC STATUS` and `HEALTH STATUS`; `OutOfSync` or `Missing` means Argo CD has not applied `platform/cloudflared`, and `argocd app sync cloudflared --core` applies it, after which the `ExternalSecret` writes the Secret within seconds.

3. **Cloudflare's view:** in the Cloudflare dashboard, **Networking → Tunnels** shows `rl-onprem` and its status; select it to open its overview page.

    **Expected:** a working tunnel is `Healthy`, which Cloudflare's [tunnel observability page](https://developers.cloudflare.com/tunnel/observability/) defines as "active and serving traffic through four connections to the Cloudflare global network". While the alert fires, the status is `Down` (connected before, the `cloudflared` process now stopped) or `Degraded` (running, but at least one connection failed). The overview page's **Connectors** list, as the screen shows it, lists the replicas connected: none while the tunnel is `Down`, both once it works.

4. **The site's internet connection:** the router's WAN status (`rl-onprem-rt01`'s web interface, **Status**), and from the workstation on the site network, `curl -sI https://www.cloudflare.com/ | head -1` (`HTTP/2 200` or a redirect means the connection works).

## Likely causes

- The tunnel's token was replaced (a rotation) and the `ExternalSecret` has not refreshed yet (it refreshes hourly), or cannot read Secrets Manager.
- The site's internet connection is down (ISP or router).
- The pods cannot be scheduled (nodes down, or both replicas' nodes unavailable).

## Fixes

- **Pods failing on a stale token** (risk low, reversible, command and OpenTofu): sync the `ExternalSecret` at once rather than at its next refresh, then restart cloudflared. Never edit the Secret by hand: the `ExternalSecret` overwrites it with the entry's value.

    1. **Sync the `ExternalSecret`,** recording the time first, since the `SecretSynced` condition stays from the last sync and does not show whether this one ran:

        ```bash
        annotated_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        kubectl -n cloudflared annotate externalsecret cloudflared-tunnel-token force-sync="$(date +%s)" --overwrite
        sleep 15
        echo "Annotated at: ${annotated_at}"
        kubectl -n cloudflared get externalsecret cloudflared-tunnel-token -o jsonpath='{.status.refreshTime}{" "}{.status.conditions[?(@.type=="Ready")].status}{"\n"}'
        ```

        **Expected:** `externalsecret.external-secrets.io/cloudflared-tunnel-token annotated`; `Annotated at:` and the time; then a refresh time (`.status.refreshTime`) the same as or later than that time, and `True`. A refresh time earlier than the annotation time means this sync has not run yet: run the last line again after 15 seconds. `False` means External Secrets cannot read the entry: follow Check 2.

    2. **Restart cloudflared,** so it reads the synced Secret:

        ```bash
        kubectl -n cloudflared rollout restart deployment/cloudflared
        kubectl -n cloudflared rollout status deployment/cloudflared --timeout=120s
        kubectl -n cloudflared logs deploy/cloudflared --tail=30
        ```

        **Expected:** `deployment.apps/cloudflared restarted`; then `deployment "cloudflared" successfully rolled out`; the log shows no `Provided Tunnel token is not valid`; Check 1 shows both pods `Running` and `1/1`; Check 3 shows the tunnel `Healthy`, and the alert resolves. If the log still shows `Provided Tunnel token is not valid`, the Secrets Manager entry itself is stale: rewrite it with step 3, then run steps 1 and 2 again.

    3. **Rewrite the entry from the tunnel** with OpenTofu, only when step 2 found it stale. OpenTofu writes the tunnel's current token to `rl/onprem/cloudflared/tunnel-token` (`aws_secretsmanager_secret_version.tunnel_token` in `russetleaf-infra/envs/onprem`). First check, read-only:

        ```bash
        git -C ~/GitHub/russetleaf-infra branch --show-current
        aws sts get-caller-identity --profile rl-onprem-admin --query Arn --output text
        direnv exec ~/GitHub/russetleaf-infra/envs/onprem sh -c '[ -n "${TF_VAR_state_passphrase}" ]' && echo "Passphrase set" || echo "Passphrase NOT set"
        ```

        **Expected:** `main` (if not, commit or set aside the work in that clone, run `git -C ~/GitHub/russetleaf-infra switch main` and `git -C ~/GitHub/russetleaf-infra pull`, then run this block again); an ARN containing `AWSReservedSSO_admin`; then `Passphrase set`. If the `aws sts` line fails, sign in: `aws sso login --sso-session russetleaf` opens the AWS access portal, `https://russetleaf.awsapps.com/start`, which asks, in the order it shows them, for the IAM Identity Center user's name and its password, both in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a touch of a YubiKey, its MFA device, and then, if it appears, an approval screen for a client whose name begins with `botocore-client-`, where the operator selects its allow button; the profile `rl-onprem-admin` is russetleaf-onprem with the `admin` permission set, which the AWS provider uses. Then run the block again.

        Change to the folder, on a line of its own, so that direnv loads its `.envrc` (the state passphrase) when the prompt returns:

        ```bash
        cd ~/GitHub/russetleaf-infra/envs/onprem
        ```

        Then check whether the Bitwarden CLI is already unlocked in this terminal:

        ```bash
        export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
        bw status | jq -r '"project vault: \(if ((.userEmail // "") | endswith("@russetleaf.dev")) then "yes" else "NO" end)", (if .status == "unlocked" then "Bitwarden unlocked" else "Bitwarden LOCKED" end)'
        ```

        **Expected:** `project vault: yes` (only yes or no is printed, never the address), then `Bitwarden unlocked` or `Bitwarden LOCKED`. Unlock it only if it prints `Bitwarden LOCKED`, in a block of its own, since `bw unlock` asks `Master password:`: the Bitwarden master password of the project's account, typed from memory. The block sets the data folder too, so both variables last in the terminal:

        ```bash
        export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
        export BW_SESSION="$(bw unlock --raw)"
        ```

        Then load the Cloudflare token, the Cloudflare account's and zone's IDs, the operator's address, the Google OAuth client and the Slack webhook, which the root module needs for any plan, without showing them. The exports must last in the terminal for the plan and the apply, so this block runs on its own; it prints only `Syncing complete.`:

        ```bash
        export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
        bw sync
        cf_item='Cloudflare russetleaf - rl-onprem-opentofu API token'
        export CLOUDFLARE_API_TOKEN="$(bw get password "${cf_item}")"
        export TF_VAR_cloudflare_account_id="$(bw get item "${cf_item}" | jq -r '.fields[]? | select(.name == "Account ID") | .value')"
        export TF_VAR_cloudflare_zone_id="$(bw get item "${cf_item}" | jq -r '.fields[]? | select(.name == "Zone ID") | .value')"
        export TF_VAR_operator_email="$(bw get username 'Google Workspace russetleaf - operator login')"
        export TF_VAR_google_oauth_client_id="$(bw get username 'Google Workspace russetleaf - rl-onprem-access OAuth client')"
        export TF_VAR_google_oauth_client_secret="$(bw get password 'Google Workspace russetleaf - rl-onprem-access OAuth client')"
        export TF_VAR_slack_onprem_alerts_webhook_url="$(bw get notes 'Slack russetleaf #rl-onprem-alerts - incoming webhook')"
        unset cf_item
        ```

        Then check that each is set, and initialize:

        ```bash
        for v in TF_VAR_state_passphrase CLOUDFLARE_API_TOKEN TF_VAR_cloudflare_account_id TF_VAR_cloudflare_zone_id TF_VAR_operator_email TF_VAR_google_oauth_client_id TF_VAR_google_oauth_client_secret TF_VAR_slack_onprem_alerts_webhook_url; do
          [ -n "${!v}" ] && echo "${v} set" || echo "${v} EMPTY"
        done
        ls onprem.auto.tfvars
        tofu init
        ```

        **Expected:** each of the eight names followed by `set`; `onprem.auto.tfvars`; and `OpenTofu has been successfully initialized!`. Then plan, save the plan as text for review, and check it with `tools/check_plan.py`, whose JSON input holds sensitive values in clear, so it is written to memory, never shown, and deleted at once:

        ```bash
        tofu plan -out=onprem.tfplan
        tofu show -no-color onprem.tfplan > /dev/shm/onprem-plan.txt
        tofu show -json onprem.tfplan > /dev/shm/onprem-plan.json
        AWS_PROFILE=rl-onprem-admin python3 ../../tools/check_plan.py /dev/shm/onprem-plan.json; rm -f /dev/shm/onprem-plan.json
        ```

        **Expected:** in the saved plan, `aws_secretsmanager_secret_version.tunnel_token` updated or replaced, with the tunnel itself unchanged, and nothing else; then `0 problem(s)`. If the plan changes anything else (the tunnel replaced, other resources), stop and do not apply: the drift is a change of its own, reviewed before it is applied. Otherwise apply it:

        ```bash
        tofu apply onprem.tfplan
        rm onprem.tfplan /dev/shm/onprem-plan.txt
        ```

        **Expected:** `Apply complete!`, with the change the plan showed. Then lock Bitwarden and clear the secrets from the shell, in a block of its own, since `unset` must act on the terminal itself:

        ```bash
        export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
        bw lock
        unset BW_SESSION TF_VAR_state_passphrase CLOUDFLARE_API_TOKEN TF_VAR_cloudflare_account_id TF_VAR_cloudflare_zone_id TF_VAR_operator_email TF_VAR_google_oauth_client_id TF_VAR_google_oauth_client_secret TF_VAR_slack_onprem_alerts_webhook_url
        ```

        **Expected:** `Your vault is locked.` Then run steps 1 and 2 again.

- **The token may have leaked** (risk medium, command and OpenTofu): the tunnel token's fix in the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/).

    **Expected:** the credential leak runbook's own checks pass; Check 1 shows both pods `Running` and `1/1`, and Check 3 the tunnel `Healthy`.

- **Internet down:** nothing in the cluster helps; record it in the thread and check the status page of the internet provider.

    **Expected:** once the connection is back, Check 4 prints `HTTP/2 200` or a redirect, and the tunnel returns to `Healthy` on its own, as `cloudflared` reconnects.

## Escalation

Declare a SEV1. An outage at Cloudflare (its status page) is waited out and recorded.

## CloudflaredConnectionsLow

The warning `CloudflaredConnectionsLow` fires when cloudflared has held fewer than four connections to Cloudflare in all for 10 minutes, or when its metrics are not scraped. The site still answers through the connections left. Each connector normally holds four.

1. **The connections per pod**, from Prometheus through the API server's service proxy:

    ```bash
    kubectl get --raw '/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:http-web/proxy/api/v1/query?query=cloudflared_tunnel_ha_connections' | jq -r '.data.result[] | "\(.metric.pod) \(.value[1])"'
    ```

    **Expected:** one line per `cloudflared` pod, its name and its number of connections; a working connector shows `4`, and while the warning fires the lines add up to fewer than four. No line at all means the ServiceMonitor `cloudflared` is not scraping: `kubectl -n cloudflared get endpoints cloudflared-metrics` then lists no address on port `2000`.

2. **The logs** of a pod with fewer than four connections:

    ```bash
    kubectl -n cloudflared logs <pod> --tail=50
    ```

    **Expected:** the pod's last 50 log lines. Repeated `failed to dial to edge` lines on both pods at the same time point to the site's upstream network; compare the router's WAN log for that time. Such lines on one pod alone point to that pod or its node.

3. **No fix in the cluster** for an upstream drop: cloudflared reconnects by itself, and its liveness probe restarts it only after a minute without any connection. If one pod alone stays low, delete it so that the Deployment replaces it:

    ```bash
    kubectl -n cloudflared delete pod <pod>
    kubectl -n cloudflared rollout status deployment/cloudflared
    ```

    **Expected:** `pod "<pod>" deleted`; then `deployment "cloudflared" successfully rolled out`; check 1 of this section shows `4` for each pod, and the warning resolves after its next evaluation.

## Related

[`SiteDown.md`](SiteDown.md); the heartbeat (healthchecks.io) also alerts if the whole site loses its connection.
