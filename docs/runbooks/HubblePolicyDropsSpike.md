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

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **What is dropped:** the agent on the alert's node is the `cilium` pod whose `NODE` is that node (`kubectl -n kube-system get pods -l k8s-app=cilium -o wide`):

    ```bash
    kubectl -n kube-system exec <agent on the node> -c cilium-agent -- hubble observe --verdict DROPPED --last 50
    ```

    **Expected:** the last 50 drops, each with its source, destination and port, and the reason (`Policy denied`). The Hubble UI (`https://network.russetleaf.dev`) shows the same, filtered by namespace.

2. **A recent policy change:** `git -C ~/GitHub/russetleaf-gitops log --oneline -10 -- '*policy*'`.

    **Expected:** the last ten commits that touched a policy file, newest first. A commit shortly before the alert, for the namespace of the dropped traffic, is the likely cause; none points to the workload instead.

## Likely causes

- A new or changed policy that leaves out traffic a workload needs.
- A workload connecting where it should not (a misconfiguration, or a compromise).

## Fixes

- **A policy too narrow** (risk low, reversible, Git): widen it in a pull request.

    **Expected:** once Argo CD has applied it, Check 1 no longer shows that flow among the drops, and the alert resolves.

- **Unexpected traffic from a pod:** treat it as a security signal; preserve evidence first ([`incident-response.md`](incident-response.md)).

    **Expected:** the incident declared and the evidence (the `hubble observe` output, the pod's details) recorded in its thread before the pod is changed.

## Escalation

Unexplained drops from a workload: declare a SEV2 security incident.

## Related

The Hubble UI; Grafana's **Hubble** dashboards.
