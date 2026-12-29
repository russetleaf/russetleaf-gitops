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

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig; `argocd ... --core` needs the context's namespace set once: `kubectl config set-context --current --namespace=argocd`.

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
- **Pods stuck after a node problem** (risk low, reversible, command): Argo CD's restart action, which the `operator` role may run while it may not patch workloads in Kubernetes (step 4.7, decision 16A). First sign in to Argo CD's server (the server route, never `--core`, which uses the caller's own Kubernetes rights and so is refused to `operator`): `argocd login deploy.russetleaf.dev --sso --grpc-web` opens a browser on `login.russetleaf.dev`, where Cloudflare Access asks for its one-time PIN (sent to the operator's address) and Google then asks for the daily account `<name>@russetleaf.dev`, its password from the Bitwarden item `Google Workspace russetleaf - operator login` and a YubiKey touch; the terminal then prints `'<name>@russetleaf.dev' logged in successfully` (**to be verified:** the CLI's route through Cloudflare Access, the need for `--grpc-web`, the message text, the **Restart** label in the UI and the flags of `argocd app actions run` are not yet checked by the verifier, and are tried in kind before step 4.7 merges). Then run `argocd app actions run smoke restart --kind Deployment --resource-name smoke --namespace smoke-test`, or in `https://deploy.russetleaf.dev` open the Application `smoke`, select the resource `Deployment` `smoke` and choose **Restart** in its actions menu. **Expected:** the command returns without an error, and `kubectl -n smoke-test rollout status deployment/smoke --timeout=180s` prints `deployment "smoke" successfully rolled out`; then check 2.
- **The gateway is not programmed after a Cilium change** (risk medium, reversible, Git and command): follow the Cilium rollback runbook (`rollback-cilium.md` in russetleaf-docs).

## Escalation

Declare a SEV1 at once. If the cause is outside the cluster (Cloudflare's status page shows an incident), post it in the thread and wait for Cloudflare.

## Related

Grafana's **Kubernetes / Compute Resources / Namespace (Pods)** dashboard for `smoke-test`; [`TunnelDown.md`](TunnelDown.md); Better Stack's monitor for `https://russetleaf.dev`.
