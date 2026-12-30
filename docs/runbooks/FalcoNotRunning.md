# Runbook: FalcoNotRunning

- **Alert:** `FalcoNotRunning`
- **Severity:** critical
- **Components:** Falco (the DaemonSet `falco` in `falco`), its modern eBPF probe, the nodes' kernels
- **Related decisions:** [ADR 1015](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1015-process-allow-listing/), [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/)

## Summary

Fewer Falco pods are ready than the cluster has nodes, for 10 minutes. On a node without a ready Falco pod, nothing watches the containers' system calls: a shell in WordPress, a write to its code or an unlisted process there raises no alert.

## Symptoms

`FalcoNotRunning` in `#rl-security`, and through the security route's critical child route in `#rl-critical` and `#rl-onprem-alerts`; the description gives the number of nodes without a ready pod. The site itself is unaffected.

## Impact

Runtime detection is blind on those nodes while it lasts: **SEV2**. If other alerts suggest an intrusion at the same time (a Kubernetes audit alert, a Hubble policy drop spike), treat it as a possible attempt to blind detection: **SEV1**, and follow the compromised container runbook (`compromised-container.md`, step 7.13) as well.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig; `argocd ... --core` needs the context's namespace set once: `kubectl config set-context --current --namespace=argocd`.

1. **Which nodes:** each node should list one pod `Running` with `READY` `1/1` (the `falco` container alone, since `falcoctl` is off: **PENDING the operator**, step 7.1's decision 2, built as option B; an answer of A or C adds the `falcoctl` sidecar, and `READY` becomes `2/2`):

    ```bash
    kubectl get nodes
    kubectl -n falco get daemonset falco
    kubectl -n falco get pods -l app.kubernetes.io/name=falco -o wide
    ```

2. **The pod's state and log:** a pod in `CrashLoopBackOff` or not ready logs why, most often when the probe fails to load:

    ```bash
    kubectl -n falco describe pod <pod>
    kubectl -n falco logs <pod> -c falco --tail=50
    kubectl -n falco logs <pod> -c falco --previous --tail=50
    ```

    Look for `modern BPF probe`, `failed to load`, `ring buffer`, `BTF`, `permission denied` or a rules error (`LOAD_ERR_`).

3. **The rules:** with `falcoctl` off (**PENDING the operator**, step 7.1's decision 2, option B), nothing is downloaded at start: Falco loads the rules shipped in its image (`/etc/falco/falco_rules.yaml`) and the custom rules from the ConfigMap `falco-custom-rules` (built from `platform/falco/base/falco-rules/`), mounted at `/etc/falco/rules.d`. A rule that Falco refuses shows as a `LOAD_ERR_` line in the `falco` container's log (step 2). Check that the ConfigMap exists and is mounted:

    ```bash
    kubectl -n falco get configmap falco-custom-rules
    kubectl -n falco exec <pod> -c falco -- ls /etc/falco/rules.d
    ```

4. **A recent change:** `argocd app history falco --core` and `git -C ~/GitHub/russetleaf-gitops log --oneline -5 -- platform/falco bootstrap/onprem/falco.yaml`, and whether a Talos upgrade ran on that node (the node's `kubectl get node <node> -o jsonpath='{.status.nodeInfo.kernelVersion}'` against the others).
5. **Admission:** a pod that the DaemonSet cannot create shows in its events, `kubectl -n falco get events --sort-by=.lastTimestamp | tail -20` (`violates PodSecurity`, or a Kyverno policy refusing it once step 6.1's exception is in place).

## Likely causes

- A Talos upgrade whose kernel the probe does not load on (a missing kernel feature, or an AppArmor change).
- A Falco or chart change, or a custom rule that Falco refuses to load (CI's `falco -V` should have caught it).
- The custom rules' ConfigMap `falco-custom-rules` missing or not mounted, or a rules file in it that Falco refuses (with `falcoctl` off, **PENDING the operator**, step 7.1's decision 2, Falco downloads no rules at start; an answer of A or C brings back `falcoctl` failing to reach `ghcr.io` as a cause).
- A node that is down or `NotReady`, which `NodeNotReady` or `KubeNodeNotReady` reports as well.
- Someone or something deleting the DaemonSet or its pods, or changing its node selector.

## Fixes

- **After a Falco change** (risk low, reversible, Git): revert the pull request; Argo CD applies the previous chart and values. A rules change that Falco refuses is reverted the same way.
- **After a Talos upgrade** (risk medium, reversible, Git): if the previous Falco version loads, pin it until a fixed release; otherwise roll the node back to the previous Talos version as the Talos upgrade runbook describes, and record the kernel feature that is missing.
- **One pod stuck** (risk low, reversible, command): `kubectl -n falco delete pod <pod>`; the DaemonSet starts it again.
- **A change made outside Git** (risk low, reversible, command): `argocd app sync falco --core` restores the DaemonSet as Git has it; record who or what changed it.

## Escalation

When Falco cannot run on a node for more than a day, record the gap in the incident thread and the risk register, and check that the node's other detections (Kubernetes audit alerts, Hubble) still report. A deletion nobody made is a security incident: follow `incident-response.md` as SEV1.

## Related

[`FalcoEventsDropped.md`](FalcoEventsDropped.md), [`FalcosidekickOutputErrors.md`](FalcosidekickOutputErrors.md), [`platform/falco/README.md`](../../platform/falco/README.md).
