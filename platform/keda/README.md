# `platform/keda`: KEDA

KEDA scales a Deployment from zero to N pods, and back to zero, on the depth of an SQS queue, so that the post summarizer costs nothing while no post waits ([Phase 2 step 2.1 spec](https://docs.russetleaf.dev/specs/phase-2/2.1-keda/), [ADR 2002](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2002-summary-pipeline-architecture/)). The Application `keda` (`bootstrap/onprem/keda.yaml`, wave 2) installs the chart `keda` 2.21.2 from `https://kedacore.github.io/charts` into the namespace `keda` (Pod Security `restricted`), with its values in `overlays/onprem/values.yaml`. Each image's tag carries its digest, since the chart has no digest value. The operator runs two replicas, of which one leads, with a `PodDisruptionBudget` of `minAvailable: 1`; the metrics server runs one, since only one may serve `external.metrics.k8s.io` in a cluster. The ServiceMonitor `keda` is in `platform/monitoring/base/servicemonitors.yaml`.

## Network policies

`base/networkpolicy.yaml` holds one `CiliumNetworkPolicy` per component, named after it, as step 6.3's policies are ([Phase 2 step 2.1 spec](https://docs.russetleaf.dev/specs/phase-2/2.1-keda/), "Network policy"; [ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/)). The Application's values source renders `overlays/onprem`, which adds the site's scaler endpoint.

| Policy | Ingress | Egress |
| --- | --- | --- |
| `keda-operator` | From the metrics server on 9666 (its gRPC metrics service); from Prometheus on 8080 | DNS to kube-dns; the API server on 6443; on `rl-onprem`, `sqs.us-east-1.amazonaws.com` on 443 by DNS name |
| `keda-operator-metrics-apiserver` | From the API server on 6443 (the `kube-apiserver`, `host` and `remote-node` entities, as step 6.3 admits the API server's calls until the rollout shows which one they carry); from Prometheus on 8080 | DNS to kube-dns; the API server on 6443; the operator on 9666 |
| `keda-admission-webhooks` | From the API server on 9443 (the same entities); from Prometheus on 8080 | DNS to kube-dns; the API server on 6443 |

Each policy is in step 6.3's rollout stage (its decision 1 A), with `enableDefaultDeny` off in both directions, so nothing is dropped until a later pull request removes those lines.

## Pending the operator

These parts of the spec are left out until the operator answers:

- **The operator's access to Secrets** (spec decision 1, its brief corrected in [`russetleaf-docs` pull request #605](https://github.com/russetleaf/russetleaf-docs/pull/605)): until it is answered, the chart's default applies, which lets the operator list and watch Secrets in every namespace, and its default `rbac.scaledRefKinds` (`apiGroup: "*"`, `kind: "*"`) grants `get` on every resource, Secrets included. The corrected options are: **A** (recommended), `permissions.operator.restrict.secret: true` and `rbac.enabledCustomScaledRefKinds: false`; **B**, `restrict.secret: true` and `rbac.scaledRefKinds` narrowed to `Deployment` and `StatefulSet` in `apps`; **C**, the chart's default; **D**, the default with `namesAllowList: [keda-aws-sqs]`, which narrows nothing in practice, since the chart applies the name list only while `restrict.secret` is `false` and leaves the cluster-wide `list`, `watch` and wildcard `get` in place.
- **KEDA's three service accounts on Kyverno's token allow-list** (spec decision 2): `keda-operator`, `keda-metrics-server` and `keda-webhook`, the names the chart renders.
- **KEDA's AWS credential for the queue** ([Phase 2 step 1.2 spec](https://docs.russetleaf.dev/specs/phase-2/1.2-aws-ai-resources/), decision 7): the `ExternalSecret` `keda-aws-sqs`, the `ClusterTriggerAuthentication` `keda-aws-sqs` and the namespace's label `russetleaf.dev/external-secrets: "true"`.

## Checkov findings in the baseline (pending the chart-baseline decision)

The seven findings below are in `.checkov-manifests.baseline`. Each is pending the operator under the chart-baseline decision (the [chart baseline deviations spec](https://docs.russetleaf.dev/specs/phase-1/chart-baseline-deviations/)); none is accepted until then.

| Resource | Finding | Why it is required | Used only for | Controls that limit it |
| --- | --- | --- | --- | --- |
| `ClusterRole` `keda-operator-minimal-cluster-role` | `CKV_K8S_155` "Minimize ClusterRoles that grant control over validating or mutating admission webhook configurations" | The operator makes its own certificates and writes their CA into the `ValidatingWebhookConfiguration` `keda-admission` and the `APIService` `v1beta1.external.metrics.k8s.io`, so the API server trusts the webhook and the metrics server; the chart grants `get`, `list`, `watch`, `patch` and `update` on `validatingwebhookconfigurations` for that | The operator alone, as the ServiceAccount `keda-operator`, for its own webhook configuration | The role holds no `create` or `delete` on webhook configurations; every change to the role reaches the cluster only from `main`, through CI's Checkov job; the AppProject `platform` limits the Application's sources and namespaces (`bootstrap/onprem/projects.yaml`); the containers run as UID 65532 with every capability dropped, no privilege escalation and a read-only root file system |
| `Deployment`s `keda-operator`, `keda-operator-metrics-apiserver` and `keda-admission-webhooks` | `CKV_K8S_38` "Ensure that Service Account Tokens are only mounted where necessary" | Each calls the API server: the operator reads `ScaledObject`s and scales their targets, the metrics server serves the external metrics API, and the webhook validates `ScaledObject`s against their targets; [ADR 1031](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1031-kubernetes-component-hardening/) names KEDA among the workloads whose token stays on | Each pod alone, as its own ServiceAccount | The token is the kubelet's bound, expiring token; the roles the chart binds (the operator's scope is spec decision 1); Kyverno's allow-list (spec decision 2) |
| The three pods | `CKV2_K8S_6` "Minimize the admission of pods which lack an associated NetworkPolicy" | Each pod has its own `CiliumNetworkPolicy` (under "Network policies"), but Checkov reads only Kubernetes `NetworkPolicy` objects, so it reports the pods as having none | Not applicable | The three `CiliumNetworkPolicy` objects in `base/networkpolicy.yaml`, enforced once step 6.3's rollout stage ends; the chart-baseline decision 1 (network policies) settles this group |
