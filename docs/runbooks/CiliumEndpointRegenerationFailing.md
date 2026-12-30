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

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **The endpoints on that node:**

    ```bash
    kubectl -n kube-system get pods -l k8s-app=cilium -o wide
    kubectl -n kube-system exec <agent on the node> -c cilium-agent -- cilium-dbg endpoint list
    ```

    **Expected:** the agent on the alert's node (its `NODE` column), then its endpoints. Endpoints not `ready` are the failing ones.

2. **Why:** `kubectl -n kube-system logs <agent> -c cilium-agent --tail=100 | grep -i regenerat`.

    **Expected:** lines about the failed regenerations, each with the endpoint's ID and the error, which names the policy or the resource the agent could not apply. No lines means the failures are older than the last 100 lines: raise `--tail`.

## Likely causes

- A policy the agent cannot compile (a new or changed CiliumNetworkPolicy).
- The agent short of memory.

## Fixes

- **A bad policy** (risk low, reversible, Git): revert it.

    **Expected:** once Argo CD has applied the revert, Check 1 shows every endpoint on the node `ready`, and the alert resolves.

- **A stuck agent** (risk low, reversible, command): `kubectl -n kube-system delete pod <agent>`, then `kubectl -n kube-system rollout status daemonset/cilium`.

    **Expected:** `pod "<agent>" deleted`; then the rollout status ends `successfully rolled out`; the new agent `Running` and `1/1`, and Check 1 shows every endpoint on the node `ready`.

## Escalation

If the endpoints serve the site, follow [`SiteDown.md`](SiteDown.md).

## Related

Grafana's **Cilium Metrics** dashboard.
