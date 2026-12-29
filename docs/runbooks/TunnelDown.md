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

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig; `argocd ... --core` needs the context's namespace set once: `kubectl config set-context --current --namespace=argocd`.

1. **The pods:**

    ```bash
    kubectl -n cloudflared get pods -o wide
    kubectl -n cloudflared logs deploy/cloudflared --tail=30
    ```

    The log shows why: an invalid token (`Provided Tunnel token is not valid`), no route to Cloudflare (timeouts to port 7844), or a crash.
2. **The token's Secret exists:** `kubectl -n cloudflared get secret cloudflared-tunnel-token` (it is made by hand until External Secrets has AWS, so a rebuild without it leaves the pods failing).
3. **Cloudflare's view:** in the Cloudflare dashboard, **Networking → Tunnels** shows `rl-onprem`; select it, and its overview page's **Connectors** list shows the replicas (in the Zero Trust dashboard, **Zero Trust → Networks → Connectors**).
4. **The site's internet connection:** the router's WAN status (`rl-onprem-rt01`'s web interface, **Status**), and from the workstation on the site network, `curl -sI https://www.cloudflare.com/ | head -1` (`HTTP/2 200` or a redirect means the connection works).

## Likely causes

- The tunnel's token was replaced (a rotation) without the Secret being updated.
- The site's internet connection is down (ISP or router).
- The pods cannot be scheduled (nodes down, or both replicas' nodes unavailable).

## Fixes

- **Pods failing on a stale token** (risk low, reversible, command): put the current token in the Secret, as in `envs/onprem`'s README in russetleaf-infra ("The tunnel token in the cluster"), then `kubectl -n cloudflared rollout restart deployment/cloudflared`; both need a member of `russetleaf-platform-admin@russetleaf.dev`, since the `operator` role may write no Secret and patch no Deployment (step 4.7, decision 16A).
- **The token may have leaked** (risk medium, command and OpenTofu): the tunnel token's fix in the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/).
- **Internet down:** nothing in the cluster helps; record it in the thread and check the status page of the internet provider.

## Escalation

Declare a SEV1. An outage at Cloudflare (its status page) is waited out and recorded.

## Related

[`SiteDown.md`](SiteDown.md); the heartbeat (healthchecks.io) also alerts if the whole site loses its connection.
