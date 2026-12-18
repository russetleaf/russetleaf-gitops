# Runbook: CiliumEndpointRegenerationFailing

- **Alert:** `CiliumEndpointRegenerationFailing`
- **Severity:** warning
- **Components:** Cilium
- **Related decisions:** [ADR 1027](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1027-cilium-cni/)

## Summary

Cilium has failed to regenerate some endpoints on a node for 15 minutes: it cannot apply the current policy or configuration to some pods.

## Symptoms

`CiliumEndpointRegenerationFailing` in `#rl-onprem-alerts`, naming the node.

## Impact

Some pods may run with stale policy: **SEV3**, or SEV2 if traffic that policy should block or allow is affected.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig; `argocd ... --core` needs the context's namespace set once: `kubectl config set-context --current --namespace=argocd`.

1. **The endpoints on that node:**

    ```bash
    kubectl -n kube-system get pods -l k8s-app=cilium -o wide
    kubectl -n kube-system exec <agent on the node> -c cilium-agent -- cilium-dbg endpoint list
    ```

    Endpoints not `ready` are the failing ones.
2. **Why:** `kubectl -n kube-system logs <agent> -c cilium-agent --tail=100 | grep -i regenerat`.

## Likely causes

- A policy the agent cannot compile (a new or changed CiliumNetworkPolicy).
- The agent short of memory.

## Fixes

- **A bad policy** (risk low, reversible, Git): revert it.
- **A stuck agent** (risk low, reversible, command): `kubectl -n kube-system delete pod <agent>`.

## Escalation

If the endpoints serve the site, follow [`SiteDown.md`](SiteDown.md).

## Related

Grafana's **Cilium Metrics** dashboard.
