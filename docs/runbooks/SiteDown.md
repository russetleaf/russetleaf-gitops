# Runbook: SiteDown

- **Alert:** `SiteDown`
- **Severity:** critical
- **Components:** WordPress (the Application `wordpress` in the namespace `wordpress`), MariaDB, the gateway `ingress-public`, Cilium
- **Related decisions:** [ADR 1044](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1044-cilium-gateway-api/), [ADR 1047](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)

## Summary

The blackbox exporter's request to `russetleaf.dev` through Cilium's gateway has failed for 2 minutes on at least one of its three targets: `/`, `/wp-login.php` or `/wp-json/`. WordPress's pods, its database, its route, or the gateway are not answering inside the cluster. This is the Phase 1 design's `WordPressSyntheticProbeFailing`.

## Symptoms

`SiteDown` in `#rl-critical` and `#rl-onprem-alerts`, with the failing target in the alert's `instance` label; usually Better Stack's uptime check alerts too. If cloudflared is also down, `TunnelDown` fires, and Cloudflare answers with error 530.

## Impact

Visitors cannot reach the site, or part of it: **SEV1**, through [`incident-response.md`](incident-response.md).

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
    for path in / /wp-login.php /wp-json/; do
      printf '%s %s\n' "${path}" "$(curl -s -o /dev/null -w '%{http_code}' "https://russetleaf.dev${path}")"
    done
    ```

    `200` on all three means the outside path works, and the probe or the gateway's view is wrong; `502` or `503`, the gateway or WordPress; `500`, WordPress itself (often its database); `301` from the probe's target alone, WordPress no longer sees the gateway's `X-Forwarded-Proto: https`; `530`, the tunnel ([`TunnelDown.md`](TunnelDown.md)).
2. **WordPress's pods and route:**

    ```bash
    kubectl -n wordpress get pods -l app.kubernetes.io/name=wordpress -o wide
    kubectl -n wordpress get httproute wordpress -o jsonpath='{.status.parents[0].conditions}'; echo
    kubectl -n wordpress logs deployment/wordpress -c wordpress --tail=50
    ```

    The web pods `Running` and `2/2`; the route's `Accepted` and `ResolvedRefs` both `True`. Pods `Running` but `1/2` fail their readiness check, `/readyz`: WordPress cannot reach its database, or is not installed. The log shows PHP's errors and Apache's.
3. **The database:** `kubectl -n wordpress get mariadb mariadb`. `Ready` `True`; otherwise follow [`MariaDBDown.md`](MariaDBDown.md). A rotation running now (`kubectl -n wordpress get jobs -l app.kubernetes.io/name=secret-rotation`) restarts WordPress, one pod at a time.
4. **The gateway:**

    ```bash
    kubectl -n ingress get gateway ingress-public
    kubectl -n ingress get svc cilium-gateway-ingress-public
    ```

    `PROGRAMMED` `True`, and the Service present. If not, Cilium's Gateway API is the cause: [`CiliumAgentNotReady.md`](CiliumAgentNotReady.md) and the Cilium rollback runbook.
5. **Argo CD:** `argocd app list --core` shows `wordpress`, `mariadb`, `ingress` and `cilium` `Synced` and `Healthy`.

## Likely causes

- WordPress's pods crash or are not ready: a bad image or values from a recent promotion, or the database or a Secret they mount missing.
- MariaDB is down or failing over.
- A route or the Gateway changed in Git, or Cilium's Gateway API stopped after a Cilium change.
- A node failure took WordPress's last ready pod.

## Fixes

- **A recent change in Git caused it** (risk low, reversible, Git): revert the pull request, usually the promotion of a chart and image digest; Argo CD applies the revert within minutes. The database is untouched by an image rollback.

    **Expected:** Check 5 shows the Applications `Synced` and `Healthy`; Check 1 prints `200` on all three paths, and the alert resolves.

- **Pods stuck after a node problem** (risk low, reversible, command): `kubectl -n wordpress rollout restart deployment/wordpress`, then `kubectl -n wordpress rollout status deployment/wordpress`, then check 2. The Application ignores the restart annotation.

    **Expected:** `deployment.apps/wordpress restarted`; then the rollout status ends `successfully rolled out`; Check 2 shows the web pods `Running` and `2/2`, and Check 1 prints `200` on all three paths.

- **The database is the cause:** [`MariaDBDown.md`](MariaDBDown.md).
- **The gateway is not programmed after a Cilium change** (risk medium, reversible, Git and command): follow the Cilium rollback runbook (`rollback-cilium.md` in russetleaf-docs).

    **Expected:** Check 4 shows `PROGRAMMED` `True` and the Service present; Check 1 prints `200`.

**Once done,** set the kubeconfig's namespace back, to the one noted in Checks if it was not `default`:

```bash
kubectl config set-context --current --namespace=default
```

**Expected:** `Context "admin@rl-onprem" modified.`

## Escalation

Declare a SEV1 at once. If the cause is outside the cluster (Cloudflare's status page shows an incident), post it in the thread and wait for Cloudflare.

## Related

Grafana's **Kubernetes / Compute Resources / Namespace (Pods)** dashboard for `wordpress`; [`TunnelDown.md`](TunnelDown.md); [`WordPressApacheWorkersSaturated.md`](WordPressApacheWorkersSaturated.md); Better Stack's monitor for `https://russetleaf.dev`.
