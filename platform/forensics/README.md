# `platform/forensics`: the prepared ground for a compromised container

What the compromised container runbook ([`docs/runbooks/compromised-container.md`](../../docs/runbooks/compromised-container.md)) needs in the cluster before an incident, since none of it can be built during one (Phase 1 [step 7.13](https://docs.russetleaf.dev/specs/phase-1/7.13-compromised-container/); [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)). The Application `forensics` (`application.yaml`, wave 0) syncs `overlays/onprem/` once it is deployed.

> [!IMPORTANT]
> Drafted ahead of step 7.13, not yet checked by the verifier and **not deployed**. Merging the prep branch deploys nothing: `application.yaml` is kept here, outside `bootstrap/onprem`, which the root Application syncs automatically. Step 7.13's deploy pull request moves it to `bootstrap/onprem/forensics.yaml` and adds the `forensics` destination to the `platform` project, and only once:
>
> - step 6.1's Kyverno and this folder's `PolicyException` are live, so only the digest of the toolkit can run in the privileged namespace;
> - step 4.6's `KubeWorkloadCreatedOutsideArgoCD` alert is live, so every use is recorded;
> - the toolkit image exists (where it is built is decision 1 of the step's spec; until then the toolkit pod names a digest of zeros and cannot start).
>
> That pull request also updates the statement of applicability (5.28, RS.AN, 8.18) and the threat model (B4), as the spec's tasks list.

## What is here

- `application.yaml`: the Application `forensics`, not deployed (above).
- `base/namespace.yaml`: the namespace `forensics`, at the `privileged` Pod Security level, normally empty.
- `base/rbac.yaml`: the Role and RoleBinding `forensics-toolkit`, for the group `oidc:russetleaf-platform-admin@russetleaf.dev` only: create, exec into, read and delete pods in `forensics`. The platform-admin role already holds these through cluster-admin's rules (step 4.7); the binding keeps the namespace usable by that group alone if the role is ever narrowed.
- `base/quarantine.yaml`: the `CiliumClusterwideNetworkPolicy` `quarantine`, whose `ingressDeny` and `egressDeny` rules cut off every pod labeled `rl/quarantine=true`, except the kubelet's probes from the pod's own node, so the container is not restarted while it is captured. It matches nothing until the runbook labels a pod. The label key and the policy's name and folder are pending decisions 2 and 3 of the step's spec.
- `toolkit/toolkit-pod.yaml`: the toolkit pod the runbook creates by hand on the affected node (it replaces `NODE_NAME`): the image `ghcr.io/russetleaf/rl-forensics` by digest, `hostPID`, a privileged container with a read-only root file system, `/var` from the host mounted read-only at `/host/var`, and an `emptyDir` `/evidence` of at most 20 GiB. The mount is read-only, the pod is not: a privileged container with `hostPID` is root on the node, and the gVisor capture writes to the host on purpose (pending decision 7 of the spec, a departure from the read-only `hostPath` of [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)). No Application syncs this folder.
- `kyverno-exception/forensics-toolkit-host-access.yaml`: the draft of the Kyverno `PolicyException` `forensics-toolkit-host-access` (only that pod, only in `forensics`, only with that digest, only `/var` from the host, every `hostPath` mount read-only), which belongs to the `kyverno-policies` Application in the `kyverno` namespace once step 6.1 merges; its header lists the two changes to step 6.1's policies that go with it.

## Every use is recorded

Creating the toolkit pod raises `KubeWorkloadCreatedOutsideArgoCD` in `#rl-security`, and the `platform` project warns of it as an orphaned resource until it is deleted. Both are intended: the exception is a standing privileged path, so each use is visible. This holds only once step 4.6's alert is live, which is why the namespace is deployed after it.

## A new toolkit release

A new `rl-forensics` release changes its digest in two files in one pull request: `toolkit/toolkit-pod.yaml` and the exception's match condition. The runbook reads the pod's manifest from this repository's `main`, after checking the clone is current, so the two never differ during an incident.
