# Runbook: HubblePolicyDropsSpike

- **Alert:** `HubblePolicyDropsSpike`
- **Severity:** warning
- **Components:** Cilium, Hubble
- **Related decisions:** [ADR 1027](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1027-cilium-cni/)

## Summary

More than one packet a second has been dropped by network policy on a node for 10 minutes: a policy is too narrow, or something is probing.

## Symptoms

`HubblePolicyDropsSpike` in `#rl-security` (its `team: security` label), naming the node.

## Impact

Legitimate traffic blocked (SEV3 to SEV2), or a probe from a pod that should not be making those connections (a security signal: SEV2).

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig; `argocd ... --core` needs the context's namespace set once: `kubectl config set-context --current --namespace=argocd`.

1. **What is dropped:**

    ```bash
    kubectl -n kube-system exec <agent on the node> -c cilium-agent -- hubble observe --verdict DROPPED --last 50
    ```

    The source, destination and port of each drop. The Hubble UI (`https://network.russetleaf.dev`) shows the same, filtered by namespace.
2. **A recent policy change:** `git -C ~/GitHub/russetleaf-gitops log --oneline -10 -- '*policy*'`.

## Likely causes

- A new or changed policy that leaves out traffic a workload needs.
- A workload connecting where it should not (a misconfiguration, or a compromise).

## Fixes

- **A policy too narrow** (risk low, reversible, Git): widen it in a pull request.
- **Unexpected traffic from a pod:** treat it as a security signal; preserve evidence first ([`incident-response.md`](incident-response.md)).

## Escalation

Unexplained drops from a workload: declare a SEV2 security incident.

## Related

The Hubble UI; Grafana's **Hubble** dashboards.
