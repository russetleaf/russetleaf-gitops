# `platform/coredns`: the cluster's DNS

CoreDNS answers every pod's DNS queries at `10.96.0.10`, the Service `kube-system/kube-dns`. Talos deploys it by default with two replicas and no PodDisruptionBudget, and both replicas can run on one node, so losing that node stops name resolution across the cluster. This folder runs it from Argo CD instead, with three replicas, one on each node, a PodDisruptionBudget, and faster eviction from a node that stops answering (Phase 1 [step 4.5](https://docs.russetleaf.dev/specs/phase-1/4.5-database-and-cache/), the failover test's finding and the operator's decision "dns: A", 2026-12-27).

## What is here

- `base/deployment.yaml`: the Deployment `coredns`, Talos 1.14's own with every field kept, and these changes:
    - three replicas, never two on one node: required pod anti-affinity on `kubernetes.io/hostname` (the operator's decision "coredns separation: B", 2026-12-27). While a node is down, its replica stays `Pending` and two serve; when the node returns, the replica starts there by itself, so nothing needs rebalancing;
    - tolerations of `node.kubernetes.io/not-ready` and `node.kubernetes.io/unreachable` for 30 seconds instead of the default 300;
    - a rolling update that replaces one pod at a time (`maxUnavailable: 1` as in the upstream add-on and Talos, plus `maxSurge: 0`, the project's own), since a fourth pod has no node to go to;
    - the restricted Pod Security profile, with `NET_BIND_SERVICE` for port 53;
    - no CPU limit, as [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/) sets ("CPU limits are not required by default") and as the upstream add-on does, so DNS is never throttled; Checkov's CKV_K8S_11 is in the baseline for it;
    - Checkov's other three findings in the baseline (the operator's decision "4.5 CoreDNS: B", 2026-12-29): CKV_K8S_25 (`NET_BIND_SERVICE`, to bind port 53 as the non-root user 65532) and CKV_K8S_38 (the ServiceAccount token, which the `kubernetes` plugin uses to watch the API server) are accepted deviations, rows N1 and N2 of the statement of applicability's [third-party charts' deviations](https://docs.russetleaf.dev/security/controls-matrix/#accepted-configuration-deviations-third-party-charts), each with its requirement and controls (every other capability dropped, user 65532 with `runAsNonRoot`, no privilege escalation, a read-only root file system, the `RuntimeDefault` seccomp profile; the ClusterRole `system:coredns` with `list` and `watch` on five read-only resources, and the bound, expiring token), and with the gap stated that `kube-system` is exempt from Pod Security admission; CKV2_K8S_6 (no Kubernetes `NetworkPolicy` selects the pod) is not accepted, and waits on the chart baseline deviations spec's decision 1 on network policies, with step 6.3's `CiliumNetworkPolicy` `coredns` as its planned control.
- `base/configmap.yaml`: the ConfigMap `coredns`, with Talos's CoreDNS configuration unchanged.
- `base/service.yaml`: the Service `kube-dns` at `10.96.0.10`.
- `base/rbac.yaml`: the ServiceAccount `coredns`, the ClusterRole and ClusterRoleBinding `system:coredns`.
- `base/pdb.yaml`: the PodDisruptionBudget `coredns`, `maxUnavailable: 1`, with `unhealthyPodEvictionPolicy: AlwaysAllow` so a failing pod never blocks a drain.
- `base/kustomization.yaml`: the image `registry.k8s.io/coredns/coredns`, by tag and digest, at the version Talos pins.

**Drain nodes one at a time.** With one CoreDNS pod per node and the budget at one, a drained node's replica stays `Pending` until that node accepts pods again (`kubectl uncordon`). Drain or upgrade the next node only after the previous one accepts pods again and its CoreDNS replica is `Ready` (`kubectl -n kube-system get pdb coredns` shows `ALLOWED DISRUPTIONS` `1`); a second drain before that waits until the first node returns.

The Application `coredns` (wave -5) syncs only by hand, like Cilium's: a broken DNS change would stop Argo CD's repo server from reaching GitHub to fetch the revert. It has no resources finalizer, so deleting the Application leaves CoreDNS running.

## Taking CoreDNS over from Talos

Talos applies its CoreDNS objects at bootstrap and never changes them again on its own: its manifest controller creates only the objects that are missing. `talosctl upgrade-k8s` is what re-applies them, by server-side apply with Talos's field manager `talos` and forced ownership, and prunes those it no longer renders. Sidero Labs' [Kubernetes upgrade guide](https://docs.siderolabs.com/kubernetes-guides/advanced-guides/upgrading-kubernetes) says that from Talos 1.13 every manifest is applied by server-side apply, that Talos "forces ownership of all fields it applies, even if they have a different field manager", and that when a service is deleted or disabled, "the resources associated with them" are pruned.

So the hand-over follows the same procedure as Cilium's and Argo CD's (`russetleaf-infra`, `envs/onprem` README, "Handing Cilium, Argo CD and CoreDNS over to Argo CD"), in this order, which never leaves the cluster without DNS:

1. A sync of the Application `coredns` applies this folder server-side; Argo CD runs it with `--force-conflicts`, so Argo CD's field manager takes every field whose value changes, and the Deployment grows to three pods, one per node, replacing the old ones one at a time.
2. `envs/onprem` turns Talos's CoreDNS off (`KubeCoreDNSConfig`, `enabled: false`) whenever `bootstrap_inline_manifests` is `false`. The running objects stay as they are.
3. A `talosctl upgrade-k8s --dry-run` lists the six CoreDNS objects as `< Pruned`, and `tools/talos_handover.py` removes them from Talos's inventory and removes their `config.k8s.io/owning-inventory` annotation, so that no `upgrade-k8s` prunes them. A second dry run prunes nothing.

No `talosctl upgrade-k8s` runs between steps 1 and 3: until step 3, it would apply Talos's two-replica Deployment again over Argo CD's. A fresh bootstrap takes the same three steps with the hand-over of Cilium and Argo CD, while Talos's CoreDNS serves DNS for Argo CD's first syncs.

Every field Talos sets is also set here, so no field is left that only Talos's stale field manager claims: under server-side apply, a field another manager still owns is not removed when an applier drops it. To drop one of Talos's fields later, first remove the `talos` entry from the object's `managedFields`.

## Rolling back

If new pods do not become ready, the rolling update stops with the old pods still serving, since `maxUnavailable` is 1 of 3, so at least two pods keep serving. While names still resolve and Argo CD can sync, revert the change in Git and sync `coredns` by hand. Only when Argo CD cannot sync, undo it from the operator's terminal, without Argo CD or DNS: `kubectl -n kube-system rollout undo deployment/coredns`, then revert the change in Git and sync `coredns` once Argo CD can fetch again. That undo changes the cluster outside GitOps, which is allowed only in a SEV1 ([ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/); [decision log](https://docs.russetleaf.dev/phase-1-russetleaf-dev/plan/#decision-log), 2026-12-28), so a SEV1 is declared in `#rl-critical` first. The [CoreDNS rollback runbook](https://docs.russetleaf.dev/runbooks/rollback-coredns/) has both ways in full.
