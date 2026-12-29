# Runbook: recover etcd after quorum is lost

> [!WARNING]
> **Draft until rehearsed.** Drafted on 2026-12-29 from Sidero Labs' disaster recovery page and `talosctl` reference for Talos v1.14 (quoted in the [step 7.10 spec](https://docs.russetleaf.dev/specs/phase-1/7.10-disaster-drill/)) and from `russetleaf-infra/envs/onprem`; no command has yet been run against a cluster for this runbook. Step 7.10 rehearses it on a local cluster with three control-plane nodes; how that drill is built (its cluster type, the copies it restores from, the drill cluster's name) waits on the spec's decisions 1 to 3, so the [Rehearsal](#rehearsal) section is pending. Tools change their commands without notice: where a command's output differs, follow what the tool shows and fix this runbook to match.

- **Alert:** none (a runbook for a situation); etcd's default alerts from `kube-prometheus-stack` (such as `etcdInsufficientMembers` and `etcdNoLeader`) are usually the first sign
- **Severity:** critical
- **Components:** etcd on the three Talos control-plane nodes, the Kubernetes API server, the virtual IP `10.10.0.10`
- **Related decisions:** [ADR 1018](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1018-disaster-recovery/), [ADR 1020](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1020-three-node-ha-onprem-cluster/), [ADR 1014](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1014-availability-levels/)

## Summary

`rl-onprem` runs etcd on all three control-plane nodes, so it keeps quorum with any two. When two nodes are lost for good (the disaster recovery plan's "two nodes fail at once" scenario), etcd has no quorum, the API server stops answering, and the virtual IP, which depends on etcd, is not held. This runbook first confirms that quorum cannot be restored by bringing a node back, then rebuilds etcd on the surviving node from a snapshot (`talosctl bootstrap --recover-from`), and rejoins the other two nodes as new machines with [`replace-node.md`](replace-node.md).

Sidero Labs: "Before starting a disaster recovery procedure, make sure that `etcd` cluster can't be recovered", and "If the quorum can be restored, restoring quorum might be a better strategy than performing full disaster recovery procedure." A recovery from a snapshot rewinds the cluster's state to the snapshot's time.

## Symptoms

- `kubectl` times out or is refused at `https://10.10.0.10:6443`; `ping 10.10.0.10` gets no reply.
- Argo CD's UI and every alert route through the cluster stop; the outside uptime check reports the site down once the pods fail, which may take a while, since running pods keep serving without the API.
- `talosctl etcd members` on the surviving node fails or lists members that do not answer.

## Impact

The cluster cannot be changed or heal itself: no scheduling, no failover, no Argo CD sync. Workloads already running on the surviving node may keep serving until they restart. **SEV1** ([`incident-response.md`](incident-response.md)): open the incident thread in `#rl-critical` before any change.

## Checks

Commands run from the workstation with the WireGuard tunnel up and the operator's talosconfig (`~/.talos/config`, written by `envs/onprem`). The talosconfig's endpoints are the three nodes' own addresses, so each command names a node that answers with `-e`, never the virtual IP.

1. **Bring up the tunnel and find the nodes that answer:**

    ```bash
    nmcli connection up rl-onprem-vpn
    for ip in 10.10.0.11 10.10.0.12 10.10.0.13; do
      echo "== ${ip}"; talosctl -n "${ip}" -e "${ip}" version 2>&1 | grep -E 'Tag:|error'
    done
    ```

    Look for: under each address, a node that answers prints two `Tag:` lines, the client's and then the server's; a node that prints only the client's `Tag:` line and an error is down or unreachable. Note the survivor's address; the commands below use it as `survivor`.

2. **The etcd service and members on each node that answers** (here the survivor is `10.10.0.13`; use the address found in step 1):

    ```bash
    survivor=10.10.0.13
    talosctl -n "${survivor}" -e "${survivor}" service etcd
    talosctl -n "${survivor}" -e "${survivor}" etcd members
    talosctl -n "${survivor}" -e "${survivor}" etcd status
    ```

    Look for: the service's state and health, and whether `etcd members` lists three members of which only one answers. If `etcd status` shows a leader and two members answering, quorum is not lost: stop here and treat the down node with [`replace-node.md`](replace-node.md).

3. **Whether a lost node can come back:** look at each down node's console ([Talos nodes setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/talos-nodes/#seeing-a-running-nodes-console)) and power. If either can be repaired and started within the incident's tolerance, do that instead: two healthy members restore quorum by themselves, and no recovery is needed.

4. **The snapshots available,** newest first. Until step 2.5's weekly snapshots and their copies exist (improvement I1-58), the only regular snapshots are the interim ones on the workstation:

    ```bash
    ls -lt ~/.local/state/russetleaf/etcd/ | head -n 5
    ```

    Look for: the newest `rl-onprem-etcd-<YYYYMMDDTHHMMSSZ>.snapshot` and its age. Every change since that time (Secrets made outside Git, Argo CD's own state, any `kubectl` change) is lost by restoring it; objects Argo CD manages come back from Git.

## Likely causes

- Two nodes failed at once: hardware, disks, or a second failure while one node was already down for maintenance or a drill.
- A node-failure or replace-node drill that took a second node down by mistake ([step 7.11 spec](https://docs.russetleaf.dev/specs/phase-1/7.11-node-failure-drills/), "Two nodes down at once by mistake").
- A wrong `talosctl reset` against a second node.

## Fixes

Follow the fixes in order. Fixes 2 to 4 are **commands**, recorded in the incident thread; none is a Git change.

### Fix 1: restore quorum by bringing a node back

**Risk:** low. **Reversible:** yes. Repair or restart one of the lost nodes (Checks, step 3); once it is up, `talosctl -n "${survivor}" -e "${survivor}" etcd status` shows two members answering and a leader, the virtual IP answers, and the third node is handled later with [`replace-node.md`](replace-node.md). Prefer this to every fix below.

### Fix 2: take the copy to recover from

**Risk:** low (read-only on the cluster). **Reversible:** yes. Make a private folder on the workstation's encrypted disk; a snapshot holds every Secret in the cluster ("Access to etcd is equivalent to root permission in the cluster", Kubernetes' etcd page), so it is never copied elsewhere:

```bash
umask 077
mkdir -p ~/.local/state/russetleaf/etcd/recovery
cd ~/.local/state/russetleaf/etcd/recovery
fresh="rl-onprem-etcd-$(date -u +%Y%m%dT%H%M%SZ).snapshot"
talosctl -n "${survivor}" -e "${survivor}" etcd snapshot "${fresh}"
```

Expected, when it succeeds: `etcd snapshot saved to "rl-onprem-etcd-<YYYYMMDDTHHMMSSZ>.snapshot"` with its size. That file, named in `${fresh}`, is the copy to recover from: it is consistent and newer than any other, so skip the direct copy below and set `recover_from="${fresh}"` for Fix 4, which restores it without `--recover-skip-hash-check`.

Sidero Labs: "If the `etcd` cluster is not healthy (for example, if quorum has already been lost), the `talosctl etcd snapshot` command might fail." If it fails, copy the database directly from the survivor's data directory, which "might not be fully consistent (if the `etcd` process is running)":

```bash
talosctl -n "${survivor}" -e "${survivor}" cp /var/lib/etcd/member/snap/db .
ls -l db
```

When the fresh snapshot failed, choose the file to recover from:

- the direct copy `db`, when it is newer than the newest regular snapshot (Checks, step 4), which is the usual case; the restore then needs `--recover-skip-hash-check`;
- otherwise the newest regular snapshot, copied into this folder, with no extra flag; set its name for Fix 4 (`recover_from=rl-onprem-etcd-<YYYYMMDDTHHMMSSZ>.snapshot`, the file's real name).

Take the direct copy **before** Fix 3: wiping EPHEMERAL deletes the survivor's etcd data.

### Fix 3: wipe EPHEMERAL on every control-plane node that is up

**Risk:** high: it deletes the node's etcd data and everything else on EPHEMERAL. The local-path volumes are on a separate user volume, `local-path-provisioner` (`envs/onprem/talos.tf`), which a wipe by label keeps ("just wipe selected system disk partitions by label but keep other partitions intact", Sidero Labs' reset page). **Reversible:** no; only Fix 2's copy brings the etcd data back. Sidero Labs: "If a control plane node is up but `etcd` isn't, wipe the node's EPHEMERAL partition to remove the `etcd` data directory". Run it on the survivor, and on any other control-plane node that is up but whose etcd cannot join:

```bash
talosctl -n "${survivor}" -e "${survivor}" reset --graceful=false --reboot --system-labels-to-wipe=EPHEMERAL
```

The node restarts. Then check that etcd waits to be bootstrapped; Sidero Labs: "At this point, all control plane nodes should boot up, and `etcd` service should be in the `Preparing` state.":

```bash
talosctl -n "${survivor}" -e "${survivor}" service etcd
```

Expected: `STATE` `Preparing`. Run it again after a minute while the node is still starting.

### Fix 4: bootstrap etcd from the copy

**Risk:** high. **Reversible:** no (a second wipe and bootstrap is the only way back). Run it "against any control plane node", here the survivor, from the folder of Fix 2. For the direct copy:

```bash
talosctl -n "${survivor}" -e "${survivor}" bootstrap --recover-from=./db --recover-skip-hash-check
```

For a regular snapshot, without the flag:

```bash
talosctl -n "${survivor}" -e "${survivor}" bootstrap --recover-from="./${recover_from}"
```

Then wait for etcd, the virtual IP and the API server:

```bash
talosctl -n "${survivor}" -e "${survivor}" etcd members
talosctl -n "${survivor}" -e "${survivor}" service etcd
kubectl get --raw /readyz
kubectl get nodes
```

Expected: one etcd member, the survivor; the service `Running` and `OK`; `ok` from `/readyz` through the virtual IP; the survivor's node `Ready` and the two lost nodes `NotReady`. Record the time from "quorum lost" to `ok` in the incident thread.

### Fix 5: rejoin the two lost nodes

**Risk:** medium. **Reversible:** yes, until the nodes join. For each lost node, one at a time: delete its old `Node` object (`kubectl delete node <node>`), then follow [`replace-node.md`](replace-node.md)'s Fixes 3, 4 and 5 to re-install it (or its replacement) in maintenance mode, re-apply its configuration from `envs/onprem` and check it. Do **not** run replace-node's Fix 2: the restored etcd has one member, the survivor, so there is no old member to remove, and `etcd remove-member` is not needed; nor is the out-of-service taint, since the Node object is deleted. After both:

```bash
talosctl -n 10.10.0.11,10.10.0.12,10.10.0.13 -e "${survivor}" etcd status
kubectl get nodes
```

Expected: three members with one leader and no errors; three nodes `Ready`.

### Fix 6: check the platform and the data

**Risk:** low. **Reversible:** yes.

```bash
kubectl -n argocd get applications
kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide
kubectl -n wordpress get mariadb mariadb
kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.replication}' | jq
curl -sS -o /dev/null -w '%{http_code}\n' https://russetleaf.dev/
```

Expected: every Application `Synced` and `Healthy` (sync by hand any that Argo CD holds out of sync, after reading its diff); three CoreDNS pods on three nodes; MariaDB `Ready` with one primary, and its replica's `slaveIORunning` and `slaveSQLRunning` `true`; `200` from the site. If neither MariaDB member's node survived, the database is restored from its newest backup with the data rollback runbook (`rollback-data.md`, step 7.8).

Then delete the recovery folder, which holds every Secret: `rm -r ~/.local/state/russetleaf/etcd/recovery`. Keep the interim snapshots as they are.

## Escalation

Declare a SEV1 at once ([`incident-response.md`](incident-response.md)). If Fix 4 fails or no usable copy exists, the cluster is rebuilt from nothing with the bootstrap order in the [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/), and the data restored from its backups. If the cause may be a compromise, stop and follow `cluster-compromise.md` (step 7.14) instead: restoring a snapshot would bring back the attacker's changes.

## Rehearsal

Pending the [step 7.10 spec](https://docs.russetleaf.dev/specs/phase-1/7.10-disaster-drill/)'s decisions 1 to 3, which decide the drill cluster's type and build, the copies it restores from, and its name. The spec's approach, step 6, lists what the rehearsal runs: a regular snapshot, two control-plane nodes stopped for good, quorum confirmed lost, the direct copy, the wipe, the bootstrap, the two nodes rejoined, and the virtual IP, Argo CD and MariaDB checked, with the time from "quorum lost" to "API answering" recorded here and in the decision log. Every rehearsal command passes the drill cluster's own `--talosconfig` and `--kubeconfig`, never the production files above.

## Related

- [`replace-node.md`](replace-node.md), [`cold-start.md`](cold-start.md), [`MariaDBDown.md`](MariaDBDown.md)
- The [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/#scenarios), "Two nodes fail at once"
- Sidero Labs, [disaster recovery](https://docs.siderolabs.com/talos/v1.14/build-and-extend-talos/cluster-operations-and-maintenance/disaster-recovery) and the [`talosctl` reference](https://docs.siderolabs.com/talos/v1.14/reference/cli), v1.14
- Kubernetes, [operating etcd clusters](https://kubernetes.io/docs/tasks/administer-cluster/configure-upgrade-etcd/)
