# Runbook: SiteDown

- **Alert:** `SiteDown`
- **Severity:** critical
- **Components:** The smoke app (WordPress from step 5.2), the gateway `ingress-public`, Cilium
- **Related decisions:** [ADR 1044](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1044-cilium-gateway-api/)

## Summary

The blackbox exporter's request to `russetleaf.dev` through Cilium's gateway has failed for 2 minutes. The site's own pods, its route, or the gateway are not answering inside the cluster.

## Symptoms

`SiteDown` in `#rl-critical` and `#rl-onprem-alerts`; usually Better Stack's uptime check alerts too. If cloudflared is also down, `TunnelDown` fires, and Cloudflare answers with error 530.

## Impact

Visitors cannot reach the site: **SEV1**, through [`incident-response.md`](incident-response.md).

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

`argocd ... --core` reads the namespace of the kubeconfig's current context, so before the first `argocd` command, note that namespace and set it to `argocd`:

```bash
kubectl config view --minify -o jsonpath='{..namespace}'; echo
kubectl config set-context --current --namespace=argocd
```

**Expected:** the current namespace (an empty line means `default`; note it, since `set-context` changes the kubeconfig itself, not only this terminal), then `Context "admin@rl-onprem" modified.` The end of [Fixes](#fixes) sets it back.

1. **From outside:** does the site answer through Cloudflare?

    ```bash
    curl -s -o /dev/null -w '%{http_code}\n' https://russetleaf.dev/
    ```

    `200` means the outside path works, and the probe or the gateway's view is wrong; `502` or `503`, the gateway or the app; `530`, the tunnel ([`TunnelDown.md`](TunnelDown.md)).
2. **The app's pods and route:**

    ```bash
    kubectl -n smoke-test get pods -o wide
    kubectl -n smoke-test get httproute smoke -o jsonpath='{.status.parents[0].conditions}'; echo
    ```

    The pods `Running` and `1/1`; the route's `Accepted` and `ResolvedRefs` both `True`.
3. **The gateway:**

    ```bash
    kubectl -n ingress get gateway ingress-public
    kubectl -n ingress get svc cilium-gateway-ingress-public
    ```

    `PROGRAMMED` `True`, and the Service present. If not, Cilium's Gateway API is the cause: [`CiliumAgentNotReady.md`](CiliumAgentNotReady.md) and the Cilium rollback runbook.
4. **Argo CD:** `argocd app list --core` shows `smoke`, `ingress` and `cilium` `Synced` and `Healthy`.

## Likely causes

- The app's pods crash or are not ready (a bad image or configuration from a recent sync).
- A route or the Gateway changed in Git, or Cilium's Gateway API stopped after a Cilium change.
- A node failure took the app's last ready pod.

## Fixes

- **A recent change in Git caused it** (risk low, reversible, Git): revert the pull request; Argo CD applies the revert within minutes.

    **Expected:** Check 4 shows the Application `Synced` and `Healthy`; Check 1 prints `200`, and the alert resolves.

- **Pods stuck after a node problem** (risk low, reversible, command): `kubectl -n smoke-test rollout restart deployment/smoke`, then `kubectl -n smoke-test rollout status deployment/smoke`, then check 2.

    **Expected:** `deployment.apps/smoke restarted`; then `deployment "smoke" successfully rolled out`; Check 2 shows the pods `Running` and `1/1`, and Check 1 prints `200`.

- **The gateway is not programmed after a Cilium change** (risk medium, reversible, Git and command): follow the Cilium rollback runbook (`rollback-cilium.md` in russetleaf-docs).

    **Expected:** Check 3 shows `PROGRAMMED` `True` and the Service present; Check 1 prints `200`.

**Once done,** set the kubeconfig's namespace back, to the one noted in Checks if it was not `default`:

```bash
kubectl config set-context --current --namespace=default
```

**Expected:** `Context "admin@rl-onprem" modified.`

## Escalation

Declare a SEV1 at once. If the cause is outside the cluster (Cloudflare's status page shows an incident), post it in the thread and wait for Cloudflare.

## Related

Grafana's **Kubernetes / Compute Resources / Namespace (Pods)** dashboard for `smoke-test`; [`TunnelDown.md`](TunnelDown.md); Better Stack's monitor for `https://russetleaf.dev`.
