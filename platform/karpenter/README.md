# Karpenter's node pools: the worker nodes of rl-use1

Karpenter launches the worker nodes of `rl-use1`, the EKS cluster of aws.russetleaf.dev, from the `EC2NodeClass` and NodePool `general`, and the `EC2NodeClass` and NodePool `web` for WordPress, in `overlays/aws/` ([Phase 3 plan, step 2.3](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/plan/#step-23-karpenter-nodepool); [spec](https://docs.russetleaf.dev/specs/phase-3/2.3-karpenter-nodepool/); [ADR 3008](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3008-karpenter-node-pools/)). The Karpenter controller, its CRDs, its roles, the instance profile `rl-aws-karpenter-node` and the interruption queue are installed by `russetleaf-infra` (Phase 3 step 1.5); the system pods run on the managed node group `rl-use1-sys` (step 1.4). Karpenter runs on AWS only.

The Application `karpenter` (`bootstrap/aws/karpenter.yaml`), named as the step 2.1 spec's wave table names it, syncs `overlays/aws/` in the first wave, before every other component.

## The node class

- **Bottlerocket at a pinned release** (`alias: bottlerocket@v1.72.0`), the managed nodes' release, never `@latest`, which Karpenter's NodeClasses page advises against in production because every new AMI then drifts and replaces the nodes. Renovate's custom manager in `renovate.json` tracks Bottlerocket's GitHub releases and opens a pull request for the alias. If step 1.4's spike fails, the alias becomes `al2023@v<version>` and the user data a `nodeadm` configuration.
- **The instance profile** `rl-aws-karpenter-node`, named in `spec.instanceProfile`, with `role` not set, so Karpenter writes no instance profile.
- **Discovery** of the subnets and security groups by the tag `karpenter.sh/discovery: rl-use1`.
- **Instance metadata:** IMDSv2 only, with a hop limit of 1, written out at Karpenter's defaults so a change of default cannot loosen them.
- **Volumes:** Bottlerocket's two gp3 volumes, 4 GiB for the OS and 20 GiB for the containers, as on the managed nodes, both encrypted.
- **Kubelet** ([ADR 1034](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1034-kubernetes-threat-model-coverage/)): the managed nodes' hard eviction thresholds in the `kubelet` block, so Karpenter counts them when it sizes a node; `seccomp-default` and the per-pod PID limit of 4096 in Bottlerocket's TOML user data, since the `kubelet` block has no field for them. `systemReserved` and `kubeReserved` are not set, as on the managed nodes, so Karpenter reserves what the EKS-optimized AMIs reserve for each instance type. Bottlerocket's admin container is off.
- **Tags:** `Name=rl-use1-wk` ([ADR 1041](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1041-naming-convention/)) and the provider default tags of `envs/aws` (`Project`, `Site`, `Env`, `Stack=demo`), which do not reach instances Karpenter launches, with `ManagedBy=karpenter`.

## The node pool

Spot first, with on-demand as the fallback; `amd64` only; the instance families listed in `nodepool.yaml`, sizes `large` to `2xlarge`; the startup taint `node.cilium.io/agent-not-ready=true:NoExecute` ([ADR 3003](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3003-cilium-chaining-on-eks/)), so no pod is scheduled on a new node until the Cilium agent runs there; `limits.cpu: 10`, so that with the `web` pool's 6 the two stay within the Spot vCPU quota of 16 from Phase 3 step 0.1 (**PENDING the operator:** the step 2.3 spec set 16; decision 3 of that spec, [russetleaf-docs pull request #781](https://github.com/russetleaf/russetleaf-docs/pull/781), built as its option A, recommended); consolidation of empty and underused nodes after one minute, with the default budget of 10% of the nodes written out; and `expireAfter: 24h`, since no demo lasts a day. The other values are the agent's choice, each following the plan, a decided quota or Karpenter's documented defaults, and reversible in a pull request.

## WordPress's node pool

The step 1.4 spec's decision 2, answered C by the operator on 2026-12-29 (record on branch `agent/p3-1.4-d2-record`, PR not yet opened: the spec, the decision log, the design's cost table, the overview's total and the ADR's Update are on that `russetleaf-docs` branch, not yet on `main`, so the published spec still shows the brief as pending and the ADR lacks the Update until it merges), puts WordPress on a dedicated, tainted node pool, so the internet-facing WordPress pods share a kernel only with other WordPress pods and the node agents, never with a platform pod: host pinning by sensitivity, NIST SP 800-190 §4.3.4 ([ADR 1009](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1009-gvisor-sandboxing/)'s 2026-12-29 Update).

- **`EC2NodeClass` `web`** (`ec2nodeclass-web.yaml`): the `general` class with the `Name` tag `rl-use1-web`, so the pool's instances are told apart in EC2. Keep the two classes in step; Renovate's custom manager moves both AMI aliases in one pull request.
- **NodePool `web`** (`nodepool-web.yaml`): the label `workload=wordpress`, for the required node affinity in WordPress's AWS overlay (step 3.1), and the taint `dedicated=wordpress:NoSchedule`, which only the WordPress pods and the node agents' DaemonSets tolerate (the label and taint follow the Phase 2 LLM node's `workload=llm` and `dedicated=llm:NoSchedule`); the `general` pool's requirements with sizes `large` and `xlarge` only; the same startup taint and disruption settings; `limits.cpu: 6`, three `large` nodes, one per zone for WordPress's topology spread.
- **Names and limits, PENDING the operator:** two departures, each a brief for the step 2.3 spec proposed in [russetleaf-docs #781](https://github.com/russetleaf/russetleaf-docs/pull/781), pending, and built as its option A, recommended. Decision 3: the CPU limits, `general` lowered from the spec's 16 to 10 beside `web`'s 6. Decision 4: the NodePool and class are `web`, where the step 1.4 brief wrote `rl-use1-web`, because the naming standard gives objects inside a cluster no site, as `general` has none; the site is in the instances' `Name` tag. The label and taint are the agent's choice.
- **Cost:** about three `large` spot nodes in each demo hour, about $0.031 an hour each for a `c6a.large` (up to $0.077 on demand), from a third-party price list ([Vantage](https://instances.vantage.sh/aws/ec2/c6a.large?region=us-east-1)), not yet confirmed against AWS's price list; step 2.3 measures it with Infracost and OpenCost. It raises the demo hour from about $0.80 to about $0.90; the Phase 3 design's cost table and the overview's monthly total record the rise on `russetleaf-docs` branch `agent/p3-1.4-d2-record` (PR not yet opened), with the step 1.4 decision 2 record.

## What waits for the operator

- **The key of the nodes' volumes,** decision 1 of the step 2.3 spec: no `kmsKeyID` is set, so EC2 uses the account's default key `aws/ebs` (option A, recommended); options B and C add a customer managed key here and in the managed node group's launch template.
- **The spot interruption test,** decision 2 of the step 2.3 spec: nothing is built here for it; option A, recommended, is an AWS FIS experiment template and its role in `russetleaf-infra/envs/aws`.
- **The control container,** decision 3 of the step 1.5 spec: Bottlerocket's control container, which runs the SSM agent, is off until the node role is given `AmazonSSMManagedInstanceCore`, the same answer as for the managed nodes.
- **The instance families,** decision 3 of the step 1.9 spec: the list is its option A, recommended, less `t3` and `t3a`, which only the managed node group uses.

## What waits for other steps

- **Step 2.1:** the root Application and the AppProjects of `bootstrap/aws/`; the AWS `platform` AppProject must allow the cluster-scoped kinds `NodePool` (`karpenter.sh`) and `EC2NodeClass` (`karpenter.k8s.aws`).
- **`russetleaf-infra`:** the security group that the nodes use must carry the tag `karpenter.sh/discovery: rl-use1`; step 1.3 tags the private subnets only, so step 1.4 or 1.5 tags the cluster security group, or Karpenter finds no security group and launches no node.
- **Step 2.4:** every node agent's DaemonSet (Cilium, Falco, Alloy, and the AWS add-ons: the VPC CNI, kube-proxy, the EBS CSI node agent, the Pod Identity agent) must tolerate `dedicated=wordpress:NoSchedule`, or every taint, so it runs on the `web` nodes.
- **Step 3.1:** WordPress's AWS overlay gives the Rollout's pods the required node affinity for `workload=wordpress` and the toleration of `dedicated=wordpress:NoSchedule`.
- **Step 2.5:** a third kube-bench Job, `kube-bench-web`, with the toleration of the taint.

## Checks

`tools/render_manifests.py` renders the Application into `rendered/aws/karpenter.yaml`, which CI's manifests job checks with kubeconform, against the CRDs catalog's `NodePool` and `EC2NodeClass` schemas, and Checkov, which has no checks for these kinds. The acceptance tests run on the cluster in a demo session (the spec's acceptance criteria): a test Deployment scaled to 20 replicas and back to zero, the startup taint, the instance metadata and volumes of a Karpenter node, a test pod kept off the `web` nodes without the toleration and placed only there with it, every node agent running on a `web` node, and the interruption test of decision 2.

## References

- Karpenter: ["NodeClasses"](https://karpenter.sh/docs/concepts/nodeclasses/) (`amiSelectorTerms` aliases, `instanceProfile`, `metadataOptions`, Bottlerocket's default block devices, `kubelet`, `userData`), ["NodePools"](https://karpenter.sh/docs/concepts/nodepools/) and ["Disruption"](https://karpenter.sh/docs/concepts/disruption/), read 2026-12-29 for Karpenter v1.16.0
- Bottlerocket: ["Kubernetes settings"](https://bottlerocket.dev/en/os/1.44.x/api/settings/kubernetes/) (`seccomp-default`, `pod-pids-limit`), read 2026-12-29; release v1.72.0, published 2026-12-19
