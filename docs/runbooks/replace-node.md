# Runbook: repair, reset or replace a node

> [!WARNING]
> **Draft until rehearsed.** Drafted on 2026-12-29 from the `talosctl` reference for Talos v1.14, Kubernetes' node shutdown page (both quoted in the [step 7.11 spec](https://docs.russetleaf.dev/specs/phase-1/7.11-node-failure-drills/)), `russetleaf-infra/envs/onprem` and the [Talos nodes setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/talos-nodes/); no command has yet been run against a cluster for this runbook. Step 7.11 rehearses it for real on one node in a maintenance window; the target that drill is judged against (the spec's decision 2) and how a drive that leaves the project is destroyed (decisions 3 and 4) are pending, so the [Rehearsal](#rehearsal) section and the drive's disposal are not settled here. What `talosctl reset --wipe-mode all` does to the user volumes and the TPM-sealed key is not documented and is checked in the rehearsal. Tools change their commands without notice: where a command's output differs, follow what the tool shows and fix this runbook to match.

- **Alert:** none (a runbook for a situation); a node down shows first as the default `KubeNodeNotReady` and etcd member alerts, and as [`MariaDBReplicationBroken.md`](MariaDBReplicationBroken.md) or [`MariaDBDown.md`](MariaDBDown.md) when it held a database member
- **Severity:** warning (one node; the cluster keeps quorum)
- **Components:** the three Talos control-plane nodes `rl-onprem-cp01` to `rl-onprem-cp03`, etcd, the kubelet, MariaDB's two members, local-path volumes
- **Related decisions:** [ADR 1020](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1020-three-node-ha-onprem-cluster/), [ADR 1014](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1014-availability-levels/), [ADR 1010](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1010-local-storage-no-ceph/), [ADR 1018](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1018-disaster-recovery/)

## Summary

Use this runbook when one node must be taken out of the cluster and brought back: a reset to repair it (a broken install, a failed disk replaced), a node that is lost for good, or new hardware in its place. The cluster keeps etcd quorum and serves with the other two nodes throughout. The node is removed cleanly (Fix 1) or, if it cannot be reached, by force (Fix 2), re-installed in maintenance mode (Fix 3), given its configuration again from `russetleaf-infra/envs/onprem` (Fix 4), and checked (Fix 5).

The nodes, from `envs/onprem/locals.tf`:

| Node | Address | Interface | System disk | Label |
|---|---|---|---|---|
| `rl-onprem-cp01` | `10.10.0.11` | `enp0s31f6` | `/dev/nvme0n1` | `role=secondary` |
| `rl-onprem-cp02` | `10.10.0.12` | `enp1s0` | `/dev/sda` | none |
| `rl-onprem-cp03` | `10.10.0.13` | `eno1` | `/dev/nvme0n1` | `role=main` |

With two nodes down at once, etcd has lost quorum: use [`etcd-recovery.md`](etcd-recovery.md) instead.

## Symptoms

- `kubectl get nodes` shows the node `NotReady` or `Unknown`, or the node is healthy but must be repaired or replaced (planned work).
- Its pods are `Terminating` or `Pending`; a MariaDB member on it is down, and the other member is primary.
- `talosctl etcd members` lists a member that does not answer.

## Impact

One node down leaves no spare: a second failure loses etcd quorum. **SEV3** for planned work and for a node down with the site serving; **SEV2** if it lasts past a working day ([`incident-response.md`](incident-response.md)). Valkey, which is not replicated, starts empty on another node.

## Checks

Commands run from the workstation with the WireGuard tunnel up, the operator's kubeconfig and talosconfig (`~/.kube/config`, `~/.talos/config`). Set the node being replaced and one healthy node first; the examples replace `rl-onprem-cp01`:

```bash
nmcli connection up rl-onprem-vpn
node=rl-onprem-cp01
ip=10.10.0.11
healthy=10.10.0.12
```

1. **The nodes and etcd:**

    ```bash
    kubectl get nodes -o wide
    talosctl -n "${healthy}" -e "${healthy}" etcd members
    talosctl -n 10.10.0.11,10.10.0.12,10.10.0.13 -e "${healthy}" etcd status
    ```

    Look for: the other two nodes `Ready`, and their etcd members answering with one leader. If a second node is not healthy, stop: a reset now would lose quorum.

2. **MariaDB's members and where they run:**

    ```bash
    kubectl -n wordpress get mariadb mariadb
    kubectl -n wordpress get pods -l app.kubernetes.io/instance=mariadb -o wide
    ```

    Look for: the `PRIMARY` column, and whether a member runs on `${node}`. With `autoFailover: true`, the operator promotes the other member when the primary's node goes; the member on `${node}` is rebuilt in Fix 5.

3. **Local volumes on the node,** whose data is lost with it:

    ```bash
    kubectl get pv -o custom-columns='NAME:.metadata.name,NAMESPACE:.spec.claimRef.namespace,CLAIM:.spec.claimRef.name,NODE:.spec.nodeAffinity.required.nodeSelectorTerms[0].matchExpressions[0].values[0]' | grep -E "NAME|${node}"
    ```

    Look for: every claim bound to `${node}`. Each must hold only replicated or rebuildable data (the MariaDB member, a cache); anything else is backed up first, or the work stops until it is.

4. **A fresh etcd snapshot,** from a healthy node, before any change (until step 2.5's scheduled snapshots exist, improvement I1-58):

    ```bash
    umask 077
    talosctl -n "${healthy}" -e "${healthy}" etcd snapshot ~/.local/state/russetleaf/etcd/rl-onprem-etcd-"$(date -u +%Y%m%dT%H%M%SZ)".snapshot
    ```

    Expected: the snapshot's size and path printed. Note the maintenance window, or the incident, in `#rl-onprem-alerts`.

## Likely causes

- Planned work: a reinstall, a disk or hardware replaced, a node retired.
- A failed disk, power supply or board.
- A broken install that a reboot does not mend.

## Fixes

Every fix is a **command**, recorded in the incident thread or the maintenance note; Fix 3 may add a **Git change** to `russetleaf-infra` when the hardware changes.

### Fix 1: remove a node that is up

**Risk:** medium. **Reversible:** no: the node's disks are wiped. `talosctl reset` with its default `--graceful` "attempt[s] to cordon/drain node and leave etcd (if applicable)", and `--wipe-mode all` is the default "disk reset mode"; the node shuts down after the reset, since `--reboot` is not given:

```bash
talosctl -n "${ip}" -e "${ip}" reset --wipe-mode all
talosctl -n "${healthy}" -e "${healthy}" etcd members
kubectl delete node "${node}"
```

Expected: the reset drains the node and the node powers off; `etcd members` lists two members; `node "rl-onprem-cp01" deleted`. If the drain does not finish (a PodDisruptionBudget that cannot be met), read which pod it waits for before going further. Then Fix 3.

### Fix 2: remove a node that is lost for good

**Risk:** medium. **Reversible:** no. First check, at the node itself or its power, that it is **powered off**, not restarting; Kubernetes: "Before adding the taint node.kubernetes.io/out-of-service, it should be verified that the node is already in shutdown or power off state (not in the middle of restarting)." Then mark it out of service, so that its StatefulSet pods are deleted and their volumes detached, and remove its etcd member, which cannot leave by itself (`etcd remove-member` is for "a member which is in broken state. If there is no access to the node"):

```bash
kubectl taint nodes "${node}" node.kubernetes.io/out-of-service=nodeshutdown:NoExecute
talosctl -n "${healthy}" -e "${healthy}" etcd members
```

Read the lost node's member `ID` from the list, then remove it, and the node's object:

```bash
talosctl -n "${healthy}" -e "${healthy}" etcd remove-member <ID>
talosctl -n "${healthy}" -e "${healthy}" etcd members
kubectl delete node "${node}"
```

Expected: `node/rl-onprem-cp01 tainted`; then two members listed; `node "rl-onprem-cp01" deleted`, which also removes the taint. Without `kubectl delete node`, remove the taint by hand once the node is back, as Kubernetes requires ("The user is required to manually remove the out-of-service taint after the pods are moved to a new node and the user has checked that the shutdown node has been recovered"): `kubectl taint nodes "${node}" node.kubernetes.io/out-of-service=nodeshutdown:NoExecute-`.

A drive or machine that leaves the project is removed from accounts and sanitized with the [equipment disposal runbook](https://docs.russetleaf.dev/runbooks/dispose-equipment/); how a drive that cannot be purged is destroyed waits on the step 7.11 spec's decisions 3 and 4, so such a drive stays in the safe until they are answered.

### Fix 3: re-install Talos in maintenance mode

**Risk:** low. **Reversible:** yes.

- **The same hardware:** its Secure Boot keys stay enrolled in the firmware. Start it from the USB stick with the Secure Boot ISO, through the **one-time boot menu** with the firmware administrator password (Bitwarden item `<node> - firmware administrator`, for example `rl-onprem-cp01 - firmware administrator`), and choose the normal Talos entry ([Talos nodes setup guide, Part 6](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/talos-nodes/#part-6-start-talos-and-enroll-its-keys), steps 5 and 6).
- **New hardware:** follow the Talos nodes setup guide's Parts 1 to 7 in full for it, with the old node's name, including the address reservation for its new MAC address (Part 6, step 2). If its interface or system disk differs from the table above, change the node's entry in `envs/onprem/locals.tf` in a pull request to `russetleaf-infra` before Fix 4.

Then check the node from the workstation:

```bash
talosctl get securitystate --insecure --nodes "${ip}"
talosctl get links --insecure --nodes "${ip}"
talosctl get disks --insecure --nodes "${ip}"
```

Expected: `SECUREBOOT` `true`; the interface and a system disk that match the node's entry in `locals.tf`.

### Fix 4: re-apply the node's configuration

**Risk:** medium. **Reversible:** yes, until the node joins. In `russetleaf-infra/envs/onprem`, on `main`, run the [README](https://github.com/russetleaf/russetleaf-infra/blob/main/envs/onprem/README.md)'s Part 1 (the tunnel, Bitwarden and the variables, but not its check that all three nodes are in maintenance mode: only `${node}` is). The configuration already applied to the old node is recorded in the state, so the plan forces a new apply to this node with `-replace`:

```bash
tofu plan -replace="talos_machine_configuration_apply.node[\"${node}\"]" -out=onprem.tfplan
```

Then the README's Part 4 checks on the saved plan (its text read from the scratchpad file, and `tools/check_plan.py` showing `0 problem(s)`), and Part 5's apply. Expected in the plan: `talos_machine_configuration_apply.node["rl-onprem-cp01"]` replaced, and nothing else; anything more is read and understood before the apply. The node installs Talos on its system disk, restarts from it, and joins the existing etcd; the bootstrap runs only once, at the cluster's creation, and is not repeated.

### Fix 5: check the node and rebuild what lived on it

**Risk:** low, except for the MariaDB step (medium). **Reversible:** yes.

```bash
kubectl wait --for=condition=Ready "node/${node}" --timeout=20m
talosctl -n 10.10.0.11,10.10.0.12,10.10.0.13 -e "${healthy}" etcd status
kubectl get node "${node}" --show-labels
kubectl get pods -A -o wide --field-selector "spec.nodeName=${node}"
kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide
```

Expected: `node/rl-onprem-cp01 condition met`; three members agreeing on one leader, with no errors; the node's `role` label from the table above; Cilium's agent and a CoreDNS pod running on it, and three CoreDNS pods on three nodes.

Then MariaDB. A member whose local volume was on the old node stays `Pending`, since its claim is bound to a volume that no longer exists. Check which member is the replica, and only then delete that member's claim and pod; the operator sets the replica up again from the primary ([`MariaDBReplicationBroken.md`](MariaDBReplicationBroken.md)).

> [!WARNING]
> **Not a vendor production procedure.** The two `delete` commands below are adapted from the "Replica recovery" section of mariadb-operator's [replication documentation](https://github.com/mariadb-operator/mariadb-operator/blob/v26.10.2/docs/replication.md), where they simulate an error for a test and are marked "Do not perform the following steps in a production environment." The vendor documents no production procedure for a replica whose node is lost. This step is confirmed, or replaced, at the step 7.11 rehearsal.

```bash
kubectl -n wordpress get mariadb mariadb
kubectl -n wordpress get pods -l app.kubernetes.io/instance=mariadb -o wide
```

If the member on `${node}` is not the one in the `PRIMARY` column (`mariadb-1` in this example):

```bash
kubectl -n wordpress delete pvc storage-mariadb-1 --wait=false
kubectl -n wordpress delete pod mariadb-1
```

Then, after a few minutes:

```bash
kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.replication}' | jq
kubectl -n argocd get applications
```

Expected: the replica's `slaveIORunning` and `slaveSQLRunning` `true`; every Application `Synced` and `Healthy`. Close the maintenance note or the incident.

## Escalation

A second node failing during this work: etcd loses quorum; follow [`etcd-recovery.md`](etcd-recovery.md) and declare a SEV1. A MariaDB that cannot rebuild its replica: [`MariaDBDown.md`](MariaDBDown.md). Hardware that cannot be repaired: replace it (Fix 3's new-hardware case), within the [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/#scenarios)'s "hours to replace the node".

## Rehearsal

Pending the [step 7.11 spec](https://docs.russetleaf.dev/specs/phase-1/7.11-node-failure-drills/)'s decisions 2 (the target the drills are judged against), 3 and 4 (how a drive that leaves the project is sanitized and destroyed). The spec's approach, step 4, lists what the rehearsal runs: on the node that holds no MariaDB primary, Fix 1, Fix 3 with the same hardware, Fix 4 and Fix 5, with what the reset does to the user volumes and the TPM-sealed key recorded here; Fix 2 (the out-of-service taint) is runbook text and is not rehearsed.

## Related

- [`etcd-recovery.md`](etcd-recovery.md), [`cold-start.md`](cold-start.md), [`MariaDBReplicationBroken.md`](MariaDBReplicationBroken.md), [`MariaDBDown.md`](MariaDBDown.md)
- The [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/#scenarios), "Any one node fails"
- The [equipment disposal runbook](https://docs.russetleaf.dev/runbooks/dispose-equipment/)
- Sidero Labs, the [`talosctl` reference](https://docs.siderolabs.com/talos/v1.14/reference/cli) and [resetting a machine](https://docs.siderolabs.com/talos/v1.14/configure-your-talos-cluster/lifecycle-management/resetting-a-machine), v1.14
- Kubernetes, [node shutdowns](https://kubernetes.io/docs/concepts/cluster-administration/node-shutdown/)
