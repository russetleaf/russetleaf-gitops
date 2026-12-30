# `platform/runtime-classes`: sandboxed runtimes

The RuntimeClasses of `rl-onprem` (Phase 1 [step 6.5](https://docs.russetleaf.dev/specs/phase-1/6.5-gvisor/); [ADR 1009](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1009-gvisor-sandboxing/)), applied by the Application `runtime-classes` (wave 0) from `overlays/onprem/`.

## What is here

- `base/runtimeclass-gvisor.yaml`: the RuntimeClass `gvisor`, handler `runsc`, the containerd handler of the Talos extension `siderolabs/gvisor` on gVisor's default `systrap` platform. Its `scheduling.nodeSelector` is `russetleaf.dev/gvisor: "true"`: step 6.5 decision 1's option B, the recommendation, built as the default and **pending the operator**, with step 6.5 decision 3, also pending. Under B only `rl-onprem-cp02` carries the label, set per node in `russetleaf-infra` (`envs/onprem/locals.tf`, whose `labels` and `sysctls` fields `talos.tf` turns into each node's machine configuration), and has the raised `user.max_user_namespaces` gVisor needs. It is not the only node raised: under decision 3's option A or B, `rl-onprem-cp01` and `rl-onprem-cp03` are raised too, for step 5.2's decision 4A (the WordPress pods' `hostUsers: false`), so the label, not the setting, keeps gVisor on `rl-onprem-cp02`. The Application `runtime-classes` has no automated sync until decisions 1 and 3 are answered, so merging this folder deploys nothing; it is synced by hand, in a hand-off. Kubernetes merges the RuntimeClass's selector with each pod's own, and rejects a pod whose selector conflicts.

## Using it

A pod runs under gVisor with `spec.runtimeClassName: gvisor`. Kubernetes fails a pod that names a RuntimeClass that does not exist, or whose handler the node's runtime cannot run, so a workload names `gvisor` only once this Application is synced and the node's `sysctl` reads `11255` (`talosctl read /proc/sys/user/max_user_namespaces`).

To check the RuntimeClass:

```bash
kubectl get runtimeclass gvisor -o jsonpath='{.handler}{"\n"}{.scheduling.nodeSelector}{"\n"}'
```

Expected: `runsc` on the first line, and the node label from `base/runtimeclass-gvisor.yaml` as a JSON map on the second.

## Not yet built

What step 6.5 still needs, outside this folder:

- step 6.5 decisions 1 (which nodes), 2 (the WordPress trial's margin) and 3 (one user-namespace setting for step 5.2's WordPress pods and gVisor: `russetleaf-infra` #121's common `SysctlConfig` on all three nodes, or #157's per-node map, which decides whether `rl-onprem-cp02` alone keeps the raised limit this RuntimeClass's node selector assumes), pending the operator;
- the `SysctlConfig` document and the node label in `russetleaf-infra`, planned, checked and applied in a hand-off;
- Cilium's `socketLB.hostNamespaceOnly: true`, in this repo and `russetleaf-infra`, synced by hand;
- `runtimeClassName: gvisor` on the runner pods (step 5.5's scale-set values), and the Kyverno policy `runners-require-gvisor` with its CLI test, once steps 5.5 and 6.1 are on `main`;
- the runner workflows run once under gVisor, the WordPress trial, and the acceptance tests.

## References

- Kubernetes: ["Runtime Class"](https://kubernetes.io/docs/concepts/containers/runtime-class/) (the handler, `scheduling.nodeSelector`, and a pod failing on a missing RuntimeClass), checked 2026-12-27 (step 6.5 spec)
- Sidero Labs: [the gVisor extension's README](https://github.com/siderolabs/extensions/blob/main/container-runtime/gvisor/README.md) (the RuntimeClass `gvisor` with handler `runsc`), checked 2026-12-28 (step 6.5 spec)
