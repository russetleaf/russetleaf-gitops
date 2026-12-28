# `platform/forensics`: the prepared ground for a compromised container

What the compromised container runbook ([`docs/runbooks/compromised-container.md`](../../docs/runbooks/compromised-container.md)) needs in the cluster before an incident, since none of it can be built during one (Phase 1 [step 7.13](https://docs.russetleaf.dev/specs/phase-1/7.13-compromised-container/); [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)). The Application `forensics` (wave 0) syncs `overlays/onprem/`.

> [!IMPORTANT]
> Drafted ahead of step 7.13, not yet checked by the verifier and not deployed. The toolkit image does not exist yet (where it is built is decision 1 of the step's spec), so the toolkit pod names a digest of zeros and cannot start, and the Kyverno exception waits for step 6.1.

## What is here

- `base/namespace.yaml`: the namespace `forensics`, at the `privileged` Pod Security level, normally empty.
- `base/rbac.yaml`: the Role and RoleBinding `forensics-toolkit`, for the group `oidc:russetleaf-platform-admin@russetleaf.dev` only: create, exec into, read and delete pods in `forensics`. The platform-admin role already holds these through cluster-admin's rules (step 4.7); the binding keeps the namespace usable by that group alone if the role is ever narrowed.
- `base/quarantine.yaml`: the `CiliumClusterwideNetworkPolicy` `quarantine`, whose `ingressDeny` and `egressDeny` rules cut off every pod labeled `rl/quarantine=true`, except the kubelet's probes from the pod's own node, so the container is not restarted while it is captured. It matches nothing until the runbook labels a pod.
- `toolkit/toolkit-pod.yaml`: the toolkit pod the runbook creates by hand on the affected node (it replaces `NODE_NAME`): the image `ghcr.io/russetleaf/rl-forensics` by digest, `hostPID`, a privileged container with a read-only root file system, `/var` from the host read-only at `/host/var`, and an `emptyDir` `/evidence` of at most 20 GiB. No Application syncs this folder.
- `kyverno-exception/forensics-toolkit.yaml`: the draft of the Kyverno `PolicyException` `forensics-toolkit` (only that pod, only in `forensics`, only with that digest, only `/var` from the host), which belongs to the `kyverno-policies` Application in the `kyverno` namespace once step 6.1 merges; its header lists the two changes to step 6.1's policies that go with it.

## Every use is recorded

Creating the toolkit pod raises `KubeWorkloadCreatedOutsideArgoCD` in `#rl-security`, and the `platform` project warns of it as an orphaned resource until it is deleted. Both are intended: the exception is a standing privileged path, so each use is visible.

## A new toolkit release

A new `rl-forensics` release changes its digest in two files in one pull request: `toolkit/toolkit-pod.yaml` and the exception's match condition. The runbook reads the pod's manifest from this repository's `main`, so the two never differ during an incident.
