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

1. **Which agent:**

    ```bash
    kubectl -n kube-system get pods -l k8s-app=cilium -o wide
    ```

    **Expected:** one `cilium` pod per node, three in all. Healthy ones are `Running` and `1/1` `READY`; the one that is not (`0/1`, `CrashLoopBackOff`, `Pending`) is the agent to check, and its `NODE` column names the node.

2. **Its state and log:**

    ```bash
    kubectl -n kube-system exec <pod> -c cilium-agent -- cilium-dbg status --brief
    kubectl -n kube-system logs <pod> -c cilium-agent --tail=50
    ```

    **Expected:** on a healthy agent, `cilium-dbg status --brief` prints `OK`; on the failing one, it prints the failing part instead, or the `exec` fails because the container is not running, which is itself the symptom (then read the last run's log with `--previous`). In the log, the error-level and fatal lines give the reason.

3. **A recent change:** `argocd app history cilium --core` and `git -C ~/GitHub/russetleaf-gitops log --oneline -5 -- platform/cilium bootstrap/onprem/cilium.yaml`.

    **Expected:** the Application's syncs, each with its date and revision, and the last five commits that touched Cilium. A sync or a commit shortly before the alert points to a Cilium change.

4. **The node:** `kubectl get nodes` and `talosctl -n <node address> -e <node address> dmesg | tail -30`.

    **Expected:** the three nodes `Ready`, and no out-of-memory, disk or kernel errors in the node's last kernel messages. A node `NotReady`, or such errors, means the node itself is failing.

## Likely causes

- A Cilium change (chart version or values) that the node does not take.
- The node itself failing (disk, memory, kernel).
- The agent unable to reach the API server.

## Fixes

- **After a Cilium change** (risk medium, reversible, Git and command): the Cilium rollback runbook (`rollback-cilium.md` in russetleaf-docs).

    **Expected:** the rollback runbook's own checks pass: one `cilium` pod per node, `Running` and `1/1`.

- **One agent stuck** (risk low, reversible, command): `kubectl -n kube-system delete pod <pod>`; the DaemonSet starts it again. Then `kubectl -n kube-system rollout status daemonset/cilium`.

    **Expected:** `pod "<pod>" deleted`; then the rollout status ends `successfully rolled out`, and Check 1 shows the new pod `Running` and `1/1`.

- **The node failing:** follow the node's own checks; the node replacement runbook (`replace-node.md`, step 7.11).

    **Expected:** the node `Ready` again, and Check 1 shows its agent `Running` and `1/1`.

**Once done,** set the kubeconfig's namespace back, to the one noted in Checks if it was not `default`:

```bash
kubectl config set-context --current --namespace=default
```

**Expected:** `Context "admin@rl-onprem" modified.`

## Escalation

Declare an incident at the severity above.

## Related

Grafana's **Cilium Metrics** dashboard; the Cilium rollback runbook.
