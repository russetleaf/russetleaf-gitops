# Runbook: TunnelDown

- **Alert:** `TunnelDown`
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

2. **The token's Secret exists and is synced:** `kubectl -n cloudflared get externalsecret cloudflared-tunnel-token` shows `SecretSynced` and `READY` `True`, and `kubectl -n cloudflared get secret cloudflared-tunnel-token` lists the Secret. The `ExternalSecret` writes it from the Secrets Manager entry `rl/onprem/cloudflared/tunnel-token`, which OpenTofu keeps current; `SecretSyncedError` means External Secrets cannot read the entry (`kubectl -n cloudflared describe externalsecret cloudflared-tunnel-token` gives the reason; the store's own key is checked as in the credential leak runbook's External Secrets bootstrap key fix).

    **Expected:** the `ExternalSecret` `SecretSynced` with `READY` `True`, and the Secret listed. `SecretSyncedError` means External Secrets cannot read the entry, so a forced sync does not help: fix the cause that `describe` gives first. `NotFound` for the Secret with the `ExternalSecret` `SecretSynced` means it has not been written yet: sync it as in the first fix.

3. **Cloudflare's view:** in the Cloudflare dashboard, **Networking → Tunnels** shows `rl-onprem` and its status; select it to open its overview page.

    **Expected:** a working tunnel is `Healthy`, which Cloudflare's [tunnel observability page](https://developers.cloudflare.com/tunnel/observability/) defines as "active and serving traffic through four connections to the Cloudflare global network". While the alert fires, the status is `Down` (connected before, the `cloudflared` process now stopped) or `Degraded` (running, but at least one connection failed). The overview page's **Connectors** list, as the screen shows it, lists the replicas connected: none while the tunnel is `Down`, both once it works.

4. **The site's internet connection:** the router's WAN status (`rl-onprem-rt01`'s web interface, **Status**), and from the workstation on the site network, `curl -sI https://www.cloudflare.com/ | head -1` (`HTTP/2 200` or a redirect means the connection works).

## Likely causes

- The tunnel's token was replaced (a rotation) and the `ExternalSecret` has not refreshed yet (it refreshes hourly), or cannot read Secrets Manager.
- The site's internet connection is down (ISP or router).
- The pods cannot be scheduled (nodes down, or both replicas' nodes unavailable).

## Fixes

- **Pods failing on a stale token** (risk low, reversible, command): sync the `ExternalSecret` at once rather than at its next refresh, then restart cloudflared: `kubectl -n cloudflared annotate externalsecret cloudflared-tunnel-token force-sync="$(date +%s)" --overwrite`, then, once `kubectl -n cloudflared get externalsecret cloudflared-tunnel-token` shows `SecretSynced`, `kubectl -n cloudflared rollout restart deployment/cloudflared` and `kubectl -n cloudflared rollout status deployment/cloudflared`. Never edit the Secret by hand: the `ExternalSecret` overwrites it with the entry's value. If the entry itself is stale, OpenTofu writes it again from the tunnel (`envs/onprem`'s plan and apply in russetleaf-infra).

    **Expected:** `externalsecret.external-secrets.io/cloudflared-tunnel-token annotated`; `SecretSynced`; `deployment.apps/cloudflared restarted`; then `deployment "cloudflared" successfully rolled out`; Check 1 shows both pods `Running` and `1/1`; Check 3 shows the tunnel `Healthy`, and the alert resolves.

- **The token may have leaked** (risk medium, command and OpenTofu): the tunnel token's fix in the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/).

    **Expected:** the credential leak runbook's own checks pass; Check 1 shows both pods `Running` and `1/1`, and Check 3 the tunnel `Healthy`.

- **Internet down:** nothing in the cluster helps; record it in the thread and check the status page of the internet provider.

    **Expected:** once the connection is back, Check 4 prints `HTTP/2 200` or a redirect, and the tunnel returns to `Healthy` on its own, as `cloudflared` reconnects.

## Escalation

Declare a SEV1. An outage at Cloudflare (its status page) is waited out and recorded.

## Related

[`SiteDown.md`](SiteDown.md); the heartbeat (healthchecks.io) also alerts if the whole site loses its connection.
