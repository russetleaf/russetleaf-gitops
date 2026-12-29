# Runbook: cold start after all three nodes lose power

> [!WARNING]
> **Draft until rehearsed.** Drafted on 2026-12-29 from the `talosctl` reference for Talos v1.14, the [step 7.11 spec](https://docs.russetleaf.dev/specs/phase-1/7.11-node-failure-drills/), the [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/#scenarios) and the manifests in this repository; no command has yet been run against a cluster for this runbook. Step 7.11 rehearses it by cutting power to all three nodes at once; the target that drill is judged against (the spec's decision 2) is pending, so the [Rehearsal](#rehearsal) section is not settled here. Tools change their commands without notice: where a command's output differs, follow what the tool shows and fix this runbook to match.

- **Alert:** none (a runbook for a situation); the outside uptime check, Cloudflare's tunnel health notification and [`SiteDown.md`](SiteDown.md) or [`TunnelDown.md`](TunnelDown.md) are the first signs, since every alert inside the cluster stops with it
- **Severity:** critical
- **Components:** the three Talos nodes, the router `rl-onprem-rt01` and the switch `rl-onprem-sw01`, etcd, the virtual IP `10.10.0.10`, Cilium, CoreDNS, Argo CD, MariaDB, Valkey, cloudflared
- **Related decisions:** [ADR 1064](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1064-server-power-surge-protection/), [ADR 1020](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1020-three-node-ha-onprem-cluster/), [ADR 1014](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1014-availability-levels/), [ADR 1018](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1018-disaster-recovery/)

## Summary

The servers have no UPS ([ADR 1064](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1064-server-power-surge-protection/)), so a power cut stops all three nodes at once. Each node's firmware is set to power on again when power returns (**AC Recovery: Power On**, or **After Power Loss: Power On**), and Talos unlocks its disks with the TPM, so the cluster normally comes back by itself. This runbook checks it in order, from the bottom up: the network, etcd and the virtual IP, Cilium, CoreDNS, Argo CD, MariaDB, Valkey, cloudflared and the site; and it covers the planned case, shutting the cluster down for power work (Fix 1). Writes in flight at the moment of the cut may be lost; MariaDB's semi-synchronous replication (`AfterSync`) means an acknowledged write is on both members.

## Symptoms

- The site, the admin hostnames and the cluster's alerts all stop together; Cloudflare reports the tunnel down.
- The WireGuard tunnel does not connect until the router is back.
- After power returns: nodes answering one by one, the API server following once two etcd members agree.

## Impact

The site is down until the cluster is back: **SEV1** while it lasts ([`incident-response.md`](incident-response.md)); a planned shutdown is a maintenance window, noted in `#rl-onprem-alerts` beforehand.

## Checks

Run these once power is back, in order, from the workstation with the operator's kubeconfig and talosconfig (`~/.kube/config`, `~/.talos/config`), and do not go on to the next until the one before passes. Record the time power returned, and the time of each step that passes.

1. **The network:** the router and the switch first, since the nodes get their reserved addresses from the router:

    ```bash
    nmcli connection up rl-onprem-vpn
    ping -c 3 10.10.0.1
    for ip in 10.10.0.11 10.10.0.12 10.10.0.13; do ping -c 1 -W 2 "${ip}" >/dev/null && echo "${ip} up" || echo "${ip} DOWN"; done
    ```

    Expected: `Connection successfully activated`, three replies from `10.10.0.1`, and each node `up` within a few minutes. A node still `DOWN` after 10 minutes: look at its console and power light; if it did not power on by itself, press its power button, and fix its firmware's power setting afterwards ([Talos nodes setup guide, Part 3](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/talos-nodes/#part-3-firmware-settings)).

2. **etcd and the virtual IP:**

    ```bash
    talosctl -n 10.10.0.11,10.10.0.12,10.10.0.13 -e 10.10.0.11 service etcd
    talosctl -n 10.10.0.11,10.10.0.12,10.10.0.13 -e 10.10.0.11 etcd status
    ping -c 3 10.10.0.10
    kubectl get --raw /readyz
    kubectl get nodes
    ```

    Expected: etcd `Running` and `OK` on each node; three members with one leader and no errors; replies from the virtual IP; `ok`; three nodes `Ready`. If only one node is up after 15 minutes, etcd has no quorum: bring a second node back first; if two are lost for good, follow [`etcd-recovery.md`](etcd-recovery.md). If `-e 10.10.0.11` does not answer, use another node's address.

3. **Cilium:**

    ```bash
    kubectl -n kube-system rollout status daemonset/cilium --timeout=10m
    kubectl -n kube-system rollout status deployment/cilium-operator --timeout=10m
    ```

    Expected: both commands end with `successfully rolled out`. Otherwise [`CiliumAgentNotReady.md`](CiliumAgentNotReady.md).

4. **CoreDNS:**

    ```bash
    kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide
    ```

    Expected: three pods `Running` and `1/1`, one on each node. Otherwise the [CoreDNS rollback runbook](https://docs.russetleaf.dev/runbooks/rollback-coredns/)'s checks.

5. **Argo CD:**

    ```bash
    kubectl -n argocd get pods
    kubectl -n argocd get applications
    ```

    Expected: every pod `Running`; every Application `Synced` and `Healthy` within about 15 minutes, while the workloads below start. An Application still `Degraded` points at the step below that covers it.

6. **MariaDB:**

    ```bash
    kubectl -n wordpress get mariadb mariadb
    kubectl -n wordpress get pods -l app.kubernetes.io/instance=mariadb -o wide
    kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.replication}' | jq
    ```

    Expected: `READY` `True` and exactly one member in the `PRIMARY` column; the replica's `slaveIORunning` and `slaveSQLRunning` `true`. Each member boots read-only (`semiSyncBootAsReplica: true`) until the operator makes the primary writable, so a short wait is normal. If no primary is chosen after 10 minutes, or the replica reports error 1236 or a diverged GTID, do **not** delete either member's claim: both may hold the newest writes. Read the operator's log (`kubectl -n mariadb-operator logs deployment/mariadb-operator --tail=200`) and the members' logs, and follow [`MariaDBDown.md`](MariaDBDown.md) and [`MariaDBReplicationBroken.md`](MariaDBReplicationBroken.md); rebuild a replica only once the primary is writable and serving.

7. **Valkey:**

    ```bash
    kubectl -n wordpress get pods -l app.kubernetes.io/name=valkey -o wide
    ```

    Expected: `Running` and ready. Valkey is the object cache and is not persisted, so it starts empty; the site is slower until the cache fills. Otherwise [`ValkeyDown.md`](ValkeyDown.md).

8. **cloudflared and the site:**

    ```bash
    kubectl -n cloudflared rollout status deployment/cloudflared --timeout=5m
    curl -sS -o /dev/null -w '%{http_code}\n' https://russetleaf.dev/
    ```

    Expected: `deployment "cloudflared" successfully rolled out`, then `200`. The outside uptime check and Cloudflare's tunnel notification clear in Slack, and the in-cluster alerts that fired during the start clear by themselves. Record the time from power back to `200` in the incident thread.

## Likely causes

- A power cut at the site (no UPS, [ADR 1064](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1064-server-power-surge-protection/)).
- A tripped breaker or a failed power strip shared by the nodes.
- Planned power work (Fix 1).

## Fixes

### Fix 1: shut the cluster down for planned power work

**Risk:** medium. **Reversible:** yes. A **command**, in a maintenance window noted in `#rl-onprem-alerts`. Take an etcd snapshot first (until step 2.5's scheduled snapshots exist, improvement I1-58), and check that the cluster is healthy, so that it starts from a known state:

```bash
nmcli connection up rl-onprem-vpn
umask 077
talosctl -n 10.10.0.11 -e 10.10.0.11 etcd snapshot ~/.local/state/russetleaf/etcd/rl-onprem-etcd-"$(date -u +%Y%m%dT%H%M%SZ)".snapshot
talosctl -n 10.10.0.11,10.10.0.12,10.10.0.13 -e 10.10.0.11 etcd status
kubectl -n wordpress get mariadb mariadb
```

Expected: the snapshot's path; three members with one leader; MariaDB `READY` `True` with a primary. Then shut all three down together. `--force` skips the cordon and drain, which would otherwise move every pod onto the nodes still running and fail on the last one; the kubelet's own graceful shutdown (30 seconds, 10 for critical pods, Talos's defaults) still stops the pods, as step 4.5's test observed on 2026-12-27 (observed, not documented, and checked in the rehearsal):

```bash
talosctl -n 10.10.0.11,10.10.0.12,10.10.0.13 -e 10.10.0.11 shutdown --force
```

Expected: each node powers off within a few minutes. When the power work is done, power the router and the switch on first, then the nodes, and run the [Checks](#checks) from step 1.

### Fix 2: a node that does not come back

**Risk:** medium. **Reversible:** depends on the cause. With two nodes up, the cluster serves; treat the third with [`replace-node.md`](replace-node.md). With one node up, follow [`etcd-recovery.md`](etcd-recovery.md)'s Fix 1 first (bring a second node back), which needs no recovery from a snapshot.

### Fix 3: a node that does not unlock its disks

**Risk:** medium. **Reversible:** yes. A node whose console shows it waiting to unlock its encrypted volumes, or in maintenance mode, has lost its TPM-sealed key (for example after a firmware change that alters the measured boot state). Do not reset it while the rest of the cluster is down. Bring the other two nodes up first (Checks, step 2), then rebuild this node with [`replace-node.md`](replace-node.md) (Fix 1 if it answers, Fix 2 otherwise, then Fixes 3 to 5).

## Escalation

The site down past an hour after power returns: keep the SEV1 open and follow the step that fails. Two nodes that do not come back: [`etcd-recovery.md`](etcd-recovery.md). Damaged database data on both members: the data rollback runbook (`rollback-data.md`, step 7.8). Hardware damaged by the power event: [`replace-node.md`](replace-node.md), and the power protection reconsidered under [ADR 1064](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1064-server-power-surge-protection/).

## Rehearsal

Pending the [step 7.11 spec](https://docs.russetleaf.dev/specs/phase-1/7.11-node-failure-drills/)'s decision 2, the target the drills are judged against. The spec's approach, step 5, lists what the rehearsal runs: power cut to all three nodes at once in a maintenance window, the nodes starting and unlocking by themselves, the Checks above in order, the time from power back to the site answering recorded here and in the decision log, and a write loop's last row before the cut found present afterwards. Fix 1's forced shutdown is tried in the same window.

## Related

- [`etcd-recovery.md`](etcd-recovery.md), [`replace-node.md`](replace-node.md), [`SiteDown.md`](SiteDown.md), [`TunnelDown.md`](TunnelDown.md), [`MariaDBDown.md`](MariaDBDown.md), [`ValkeyDown.md`](ValkeyDown.md)
- The [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/#scenarios), "All three nodes lose power"
- Sidero Labs, the [`talosctl` reference](https://docs.siderolabs.com/talos/v1.14/reference/cli), v1.14
