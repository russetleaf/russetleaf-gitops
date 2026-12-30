# bootstrap/aws: the folder the AWS root application syncs

The root Application of `rl-use1`, the EKS cluster of the on-demand AWS demo stack, syncs this folder ([Phase 3 step 1.8](https://docs.russetleaf.dev/specs/phase-3/1.8-argo-cd-on-eks/)). At every `demo-up`, `russetleaf-infra` installs Argo CD with OpenTofu's Helm provider, with the values in `platform/argocd/overlays/onprem/values.yaml` and, on top of them, `platform/argocd/overlays/aws/values.yaml` (the `[aws]` prefix of the messages to `#rl-deploys` and of the orphaned-resource warnings to `#rl-security`, the links' address `https://localhost:8080` in place of the on-premises one, and the `cluster: rl-use1` label), writes the Slack token's Secret `argocd-notifications-secret` from Secrets Manager, and creates the root Application, in the `default` project (as `envs/onprem` renders it for a fresh bootstrap), with automatic sync; its first sync adopts the files here, which move it to `bootstrap`. Whether Argo CD's server serves TLS itself on AWS is decision 1 of the step 1.8 spec, pending the operator.

## What the folder holds

Phase 3 step 2.1 ([its spec](https://docs.russetleaf.dev/specs/phase-3/2.1-aws-root-app/)) adds the root Application and the AppProjects as files here, so Argo CD manages them from Git as on premises ([bootstrap/onprem](../onprem/README.md)), and one Application per component, each named after its component and in a file of the same name:

- `root.yaml`: the root Application, the same object step 1.8's Helm release creates (`path: bootstrap/aws`, automated sync with prune and self-heal), which Argo CD adopts on its first sync and moves from the `default` project to `bootstrap`. Unlike the on-premises root, it has no `resources-finalizer.argocd.argoproj.io`, so `demo-down` never waits on a finalizer that an Argo CD already removed would have to clear (step 1.8). Every child Application but `argocd` has the finalizer, so deleting one, as `demo-down` does in reverse wave order (step 5.1), deletes its resources. `argocd` has none, as on premises, and never prunes (`prune: false`), so deleting its Application never deletes Argo CD itself, whose Helm release `russetleaf-infra`'s `modules/eks-argocd` installs.
- `projects.yaml`: the AppProjects `bootstrap`, `platform` and `apps`, with the on-premises limits. The `platform` project lists only the chart repositories and namespaces of the Applications in this folder; each step that adds an Application adds its repository and namespace in the same change. The `apps` project has no destination until WordPress's Application (step 3.1) adds its namespace. The on-premises-only repositories and namespaces are left out, so an Application for them cannot sync here even by mistake.
- One file per component, each with the label `cluster: rl-use1`, as step 1.8 set it.

## Sync waves

Argo CD's on-premises values, which the AWS release keeps underneath its own, restore the health check for Applications, so a wave starts only once the Applications of earlier waves are healthy. The numbers follow the on-premises numbering wherever a component runs on both clusters, and the plan's order for the AWS-only ones. The table lists every Application the plan puts on `rl-use1`; those whose step has not yet added them are marked with that step.

| Wave | Applications | Why there |
|---|---|---|
| `-10` | the AppProjects | Before anything that names them |
| `-6` | `prometheus-operator-crds` | CRDs the later components' `ServiceMonitor`s need |
| `-5` | `cilium` (step 2.4, adopting the OpenTofu release of step 1.4) | As on premises; already running from step 1.4 |
| `-4` | `argocd` | As on premises; adopts the release of step 1.8 |
| `-3` | `karpenter` (step 2.3), `storage` (step 2.2), `cert-manager` and `external-secrets` (step 2.4) | Karpenter's NodePools and storage first, as the plan says |
| `-2` | `trust-manager`, `internal-ca` and `kyverno` (step 2.4), `ingress` (the Load Balancer Controller) and `external-dns` (step 2.2) | The plan's second group; Kyverno's `PolicyException`s for the AWS components ship in its own Application, before the components of wave `-1` |
| `-1` | `monitoring`, `logging`, `tracing`, `falco`, `trivy-operator`, `opencost`, `argo-rollouts` and `policy-reporter` (step 2.4) | Then monitoring and Argo Rollouts, as the plan says |
| `1` | `wordpress` (step 3.1) | Last |
| none | `seed-from-dev` (step 3.2) | Manual sync only |

## Left out

These on-premises Applications have no place on EKS and have no file here: `cloudflared`, `gateway-api` (the Gateway API CRDs, used only by the Cilium Gateway), the Cilium Gateway and its routes (`platform/ingress/base`), `local-path` (`platform/storage/base`), `mariadb-operator-crds`, `mariadb-operator`, `mariadb`, `valkey`, `secret-rotation`, `external-secrets-aws` (on EKS, External Secrets uses Pod Identity, step 2.4), the ARC runners and `smoke`.

## Checks

`tools/render_manifests.py` renders each Application here into `rendered/aws/<application>.yaml`, which CI's manifests job checks with kubeconform and Checkov like the on-premises ones (the AWS site of the tool comes with `russetleaf-gitops` pull request #61). The findings accepted in `.checkov-manifests.baseline`, a JSON file with no room for reasons, are recorded here. **Each is pending the operator** under the [chart baseline deviations spec](https://docs.russetleaf.dev/specs/phase-1/chart-baseline-deviations/), whose reasons reached the statement of applicability in [`russetleaf-docs` pull request #663](https://github.com/russetleaf/russetleaf-docs/pull/663), with the on-premises row it repeats named:

- **`argocd`: `CKV2_K8S_6`, no NetworkPolicy selects the pods of the ApplicationSet controller and the Redis secret job.** `PENDING` the operator, as row F1 of the statement of applicability (the file `/rendered/aws/argocd.yaml` in the baseline; the same mark is in `bootstrap/aws/argocd.yaml`'s header); merging does not accept it. The same finding as the on-premises row A12 of the statement of applicability, from the same chart and values, since the AWS values change neither pod. Required: nothing; row A12 records it as fixable by a values change, `global.networkPolicy.defaultDenyIngress: true` (improvement I1-151), and the fix, made in the on-premises values, reaches `rl-use1` with them. Until then, these controls limit the two pods: the chart's own ingress policies select Argo CD's other six components; nothing outside the cluster reaches the ApplicationSet controller, since no Ingress or load balancer points at any Argo CD Service, each `ClusterIP`, and the UI is reached only by port-forward through the Kubernetes API; the Redis secret job runs once at install and exits; and the demo cluster runs only for the length of a demo.

## Access

There is no public endpoint for Argo CD on AWS: its Service stays `ClusterIP`, and the UI is reached through the Kubernetes API with the view or edit access entries of Phase 3 step 1.4:

```bash
kubectl --context rl-use1 -n argocd port-forward svc/argocd-server 8080:443
```

The UI is then at `https://localhost:8080`, the address the notifications link to.
