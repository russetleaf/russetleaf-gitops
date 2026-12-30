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

2. **The token's Secret exists:** `kubectl -n cloudflared get secret cloudflared-tunnel-token` (it is made by hand until External Secrets has AWS, so a rebuild without it leaves the pods failing).

    **Expected:** the Secret listed. `NotFound` means it was never made after a rebuild: put it in as in the first fix.

3. **Cloudflare's view:** in the Cloudflare dashboard, **Networking → Tunnels** shows `rl-onprem` and its status; select it to open its overview page.

    **Expected:** a working tunnel is `Healthy`, which Cloudflare's [tunnel observability page](https://developers.cloudflare.com/tunnel/observability/) defines as "active and serving traffic through four connections to the Cloudflare global network". While the alert fires, the status is `Down` (connected before, the `cloudflared` process now stopped) or `Degraded` (running, but at least one connection failed). The overview page's **Connectors** list, as the screen shows it, lists the replicas connected: none while the tunnel is `Down`, both once it works.

4. **The site's internet connection:** the router's WAN status (`rl-onprem-rt01`'s web interface, **Status**), and from the workstation on the site network, `curl -sI https://www.cloudflare.com/ | head -1` (`HTTP/2 200` or a redirect means the connection works).

## Likely causes

- The tunnel's token was replaced (a rotation) without the Secret being updated.
- The site's internet connection is down (ISP or router).
- The pods cannot be scheduled (nodes down, or both replicas' nodes unavailable).

## Fixes

- **Pods failing on a stale token** (risk low, reversible, command): put the current token in the Secret, as in `envs/onprem`'s README in russetleaf-infra ("The tunnel token in the cluster"), then `kubectl -n cloudflared rollout restart deployment/cloudflared` and `kubectl -n cloudflared rollout status deployment/cloudflared`.

    **Expected:** `deployment.apps/cloudflared restarted`; then `deployment "cloudflared" successfully rolled out`; Check 1 shows both pods `Running` and `1/1`; Check 3 shows the tunnel `Healthy`, and the alert resolves.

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
