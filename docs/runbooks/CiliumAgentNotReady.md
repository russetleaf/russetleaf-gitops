# Runbook: CiliumAgentNotReady

- **Alert:** `CiliumAgentNotReady`
- **Severity:** critical
- **Components:** Cilium
- **Related decisions:** [ADR 1027](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1027-cilium-cni/)

## Summary

At least one Cilium agent has not been ready for 10 minutes. A node without a ready agent has no working pod network.

## Symptoms

`CiliumAgentNotReady` in `#rl-critical` and `#rl-onprem-alerts`; pods on that node fail to reach others; other alerts often follow.

## Impact

One node: **SEV2** (redundancy lost). Every node, or after a Cilium change: **SEV1**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig; `argocd ... --core` needs the context's namespace set once: `kubectl config set-context --current --namespace=argocd`.

1. **Which agent:**

    ```bash
    kubectl -n kube-system get pods -l k8s-app=cilium -o wide
    ```

2. **Its state and log:**

    ```bash
    kubectl -n kube-system exec <pod> -c cilium-agent -- cilium-dbg status --brief
    kubectl -n kube-system logs <pod> -c cilium-agent --tail=50
    ```

3. **A recent change:** `argocd app history cilium --core` and `git -C ~/GitHub/russetleaf-gitops log --oneline -5 -- platform/cilium bootstrap/onprem/cilium.yaml`.
4. **The node:** `kubectl get nodes` and `talosctl -n <node address> -e <node address> dmesg | tail -30`.

## Likely causes

- A Cilium change (chart version or values) that the node does not take.
- The node itself failing (disk, memory, kernel).
- The agent unable to reach the API server.

## Fixes

- **After a Cilium change** (risk medium, reversible, Git and command): the Cilium rollback runbook (`rollback-cilium.md` in russetleaf-docs).
- **One agent stuck** (risk low, reversible, command): `kubectl -n kube-system delete pod <pod>`; the DaemonSet starts it again.
- **The node failing:** follow the node's own checks; the node replacement runbook (`replace-node.md`, step 7.11).

## Escalation

Declare an incident at the severity above.

## Related

Grafana's **Cilium Metrics** dashboard; the Cilium rollback runbook.
