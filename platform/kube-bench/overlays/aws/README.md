# kube-bench on rl-use1: the CIS EKS benchmark on each node pool

kube-bench runs the CIS Amazon EKS Benchmark on one node of each node pool of `rl-use1`, the EKS cluster of aws.russetleaf.dev, in every demo ([Phase 3 plan, step 2.5](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/plan/#step-25-kube-bench-and-kubescape-scan); [spec](https://docs.russetleaf.dev/specs/phase-3/2.5-kube-bench-and-kubescape/); [ADR 3001](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3001-kube-bench-eks-only/)). The on-premises Jobs of Phase 1 step 7.2 are the precedent; this overlay stands on its own, since the EKS Jobs share nothing with them but the namespace's labels.

## What is here

- `namespace.yaml`: the namespace `kube-bench`, at the `privileged` Pod Security level for enforce, warn and audit, since the Jobs read the host's processes (`hostPID`) and the kubelet's files as root.
- `policy-exception.yaml`: the Kyverno exception `kube-bench-host-access`, for the pods labeled `app.kubernetes.io/name=kube-bench` in that namespace only, allowing `hostPID` and the three read-only host paths, with its requirement, its use and its limits in the file's comment. It names Phase 1 step 6.1's policies `disallow-host-namespaces` and `disallow-host-path` (russetleaf-gitops pull request #48), which step 2.4 brings to EKS.
- `jobs/`: the three Jobs, `kube-bench-sys` on the managed node group `rl-use1-sys` (`eks.amazonaws.com/nodegroup`), `kube-bench-general` on Karpenter's NodePool `general` (`karpenter.sh/nodepool`) and `kube-bench-web` on Karpenter's NodePool `web`, WordPress's dedicated nodes, whose taint `dedicated=wordpress:NoSchedule` it alone tolerates (the step 1.4 spec's decision 2, answered C by the operator on 2026-12-29 (record on branch agent/p3-1.4-d2-record, PR not yet opened); `russetleaf-gitops` pull request #91 builds the pool, whose name `web` is pending the operator as the step 2.3 spec's decision 4, [russetleaf-docs pull request #781](https://github.com/russetleaf/russetleaf-docs/pull/781)), each running `kube-bench run --targets node,controlplane,managedservices --benchmark eks-1.8.0` twice, as JSON in the container `kube-bench` and as text in `kube-bench-text`; the image `docker.io/aquasec/kube-bench` v0.17.0 by digest; `ttlSecondsAfterFinished: 600`.

The Application `kube-bench` (`bootstrap/aws/kube-bench.yaml`, wave 0, after Kyverno) keeps the namespace and the exception. The Jobs are never synced by Argo CD, as [ADR 3001](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3001-kube-bench-eks-only/) decides: they are applied by hand in step 2.5 and by `demo-up` from step 5.1.

## The choices in the job templates

- **`eks-1.8.0`:** the newest EKS benchmark in kube-bench v0.17.0 (`cfg/eks-1.8.0` and its `version_mapping`), although kube-bench's platforms page still lists `eks-1.0.1` to `eks-1.5.0`. The verifier confirms it covers Kubernetes 1.37 before the first run (the spec's first task).
- **No `policies` target:** its automated checks list RBAC objects and Secrets through the API, which needs a service account with cluster-wide read access; which identity reads the cluster's RBAC is decision 1 of the step 2.5 spec, pending the operator, and these Jobs have no token. The control plane and managed services sections are manual on EKS and read nothing.
- **The host paths of kube-bench's `job-eks.yaml`,** read-only. Bottlerocket keeps the kubelet's files under `/etc/kubernetes`; step 1.4's spike shows whether its SELinux policy lets an unprivileged container read them.
- **Hardening as on premises:** no service account token, no privilege escalation, every capability dropped, a read-only root file system and `RuntimeDefault` seccomp; a memory limit and no CPU limit ([ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/)). The first run on each pool is compared with a run of kube-bench's own `job-eks.yaml` to confirm the results match.

These choices are the agent's, each following kube-bench's own manifest, the on-premises precedent or a pending decision, and reversible in a pull request.

## Running it

With the view or edit access entry of Phase 3 step 1.4, once Kyverno (step 2.4) and this Application are synced:

```bash
kubectl --context rl-use1 apply -k platform/kube-bench/overlays/aws/jobs
kubectl --context rl-use1 -n kube-bench wait --for=condition=complete --timeout=600s job/kube-bench-sys job/kube-bench-general job/kube-bench-web
kubectl --context rl-use1 -n kube-bench logs job/kube-bench-sys -c kube-bench | jq '.Totals'
kubectl --context rl-use1 -n kube-bench logs job/kube-bench-general -c kube-bench | jq '.Totals'
kubectl --context rl-use1 -n kube-bench logs job/kube-bench-web -c kube-bench | jq '.Totals'
```

**Expected:** all three Jobs `condition met`; each `Totals` shows `total_fail` 0, or every failing check is in the `eks` section of the accepted-findings file with its requirement and controls. The text output is `kubectl logs ... -c kube-bench-text`.

## What waits for the operator

- **Decision 1 of the step 2.5 spec,** the Kubescape scan's identity: nothing is built for it here. Under its recommendation C, a ClusterRole and ClusterRoleBinding `rl-security-scan` in `platform/rbac/overlays/aws` read every resource except Secrets; the same answer settles whether the `policies` target is added to these Jobs.
- **Decision 2 of the step 2.5 spec,** Bottlerocket's own CIS reports (`apiclient report cis` and `cis-k8s` through `kubectl debug node/<id> --profile=sysadmin`): nothing is built for it here; under its recommendation B, the commands go in this README with the debug image pinned by digest.
- **The Checkov findings of the Jobs,** pending under the [chart baseline deviations spec](https://github.com/russetleaf/russetleaf-docs/blob/main/docs/specs/phase-1/chart-baseline-deviations.md) (merged in [russetleaf-docs pull request #663](https://github.com/russetleaf/russetleaf-docs/pull/663)): CI renders only what Argo CD syncs, so the Jobs are not in `.checkov-manifests.baseline`, and their findings are recorded here, as controlled deviations, for the same decision:
    - `CKV_K8S_17`, the host process namespace, and `CKV_K8S_23` and `CKV_K8S_40`, the root user: required, since kube-bench reads the kubelet's process arguments and root-owned files, which nothing narrower can do; used only by these three Jobs; limited by the exception above and the hardening in the Jobs.
    - `CKV_K8S_11`, no CPU limit: [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/) sets no CPU limits; a CPU request and a memory limit bound the Jobs, which end within ten minutes.
    - `CKV2_K8S_6`, no NetworkPolicy selects the pods: the CiliumNetworkPolicies for EKS are step 2.4's; the pods have no token and call nothing on the network.

## What waits for other steps

- **Step 2.4:** Kyverno and its policies on EKS, `docker.io/aquasec/kube-bench` in its allowed registries, and the namespace's entry in the privileged list of the EKS overlay; Loki and Alloy, which ship the Jobs' logs.
- **Phase 1 step 7.2 (russetleaf-gitops pull request #85):** the Compliance dashboard, which gains a panel counting pass, fail and warn per node pool and per run with Loki's `json` parser; and `docs/security/kube-bench-accepted.yaml`, whose `eks` section and the summary `docs/security/kube-bench-eks-<date>.md` follow the first run.
- **Step 2.3 (`russetleaf-gitops` pull request #91):** the NodePool `web` and its taint; until it merges, `kube-bench-web` stays `Pending` with no node to run on.
- **Step 2.1:** the root Application and the AppProjects of `bootstrap/aws/`; the AWS `platform` AppProject must allow the namespace `kube-bench` and the kind `PolicyException` in the namespace `kyverno`.
- **The first run in a demo session:** the anonymous kubelet check (`401` from port 10250 on a node of each pool), the Kubescape scan and its masked report, and the comparison with the on-premises scores in [ADR 1003](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1003-kubescape-cli-not-operator/).

## References

- kube-bench v0.17.0: `job-eks.yaml` (the host paths and targets), `cfg/config.yaml` (`version_mapping`, the EKS benchmarks' targets), `cfg/eks-1.8.0/` and `docs/platforms.md`, read 2026-12-29 on [GitHub](https://github.com/aquasecurity/kube-bench/tree/v0.17.0)
