# `platform/argo-workflows`: the online evaluation's workflow engine

The Argo Workflows controller, with no Argo Server ([Phase 2 step 4.6](https://docs.russetleaf.dev/specs/phase-2/4.6-online-evaluation-and-drift/); [ADR 2001](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2001-mlops-lifecycle/)): it runs the daily `CronWorkflow` `online-eval-daily`, which scores a sample of the day's summaries, compares the day's posts with the evaluation set, and logs the results to MLflow and Prometheus. It is a namespace install with a managed namespace, as the Argo Workflows [security page](https://argo-workflows.readthedocs.io/en/latest/security/) describes ("In a namespace-install the managed namespace should therefore not be the controller's namespace."): the controller runs in its own namespace `argo-workflows` and runs workflows only in `online-eval`, both on `rl-onprem-cp03`.

## Draft status

This folder is a draft built ahead of the step. **No Application syncs it:** the Application `argo-workflows` is kept as `application.yaml` in this folder, where neither the root Application (which syncs `bootstrap/onprem/` only) nor any other reads it, and `base/kustomization.yaml` does not list it; `tools/render_manifests.py`, which renders only the Applications in `bootstrap/onprem/`, does not include it. The alerts in `base/rules/` are already tested in CI, since `tools/test_alert_rules.py` reads every `platform/*/base/rules` folder.

### To sync

The step moves `application.yaml` to `bootstrap/onprem/argo-workflows.yaml` and adds the AppProject `platform`'s destinations for `argo-workflows` and `online-eval` once these are done. Each item marked PENDING waits on the operator or on the cluster:

- **PENDING the operator, decision 1** (the Argo Server): `server.enabled: false` follows its recommended option A; option B or C adds the server, its route and its threat-model entry.
- **PENDING the operator, decision 2** (WordPress access): the egress rule to WordPress in `base/networkpolicy.yaml` follows option A; the option chosen also brings the `ExternalSecret` for the reader's password and the namespace's `russetleaf.dev/external-secrets` label, and WordPress's own policy admits `online-eval`.
- **PENDING measurement on the cluster, the memory budget:** the controller's and the executor's requests and limits in `overlays/onprem/values.yaml` are placeholders. They are set from `kubectl top` after the first runs, and `rl-onprem-cp03`'s memory is checked against the Phase 2 design's [memory budget](https://docs.russetleaf.dev/phase-2-ai-mlops/design/#memory-budget), whose table records the result.
- **PENDING the operator, decision 9** (the images' registry): the policy `restrict-image-registries` (Phase 1 step 6.1) and its backstop do not list `quay.io/argoproj/workflow-controller` or `quay.io/argoproj/argoexec`, which the controller's and the executor's images come from. Argo's release workflow signs both images with a cosign key and publishes the public key (`argo-workflows-cosign.pub`) with each release; the recommended option D verifies them in place with that key, in a policy `images-argo-workflows`, and lists the two repositories, with A (the allow-list and the mirror list) as the fallback if the cosign check of the pinned digests fails.
- **PENDING the operator, decision 10** (the controller's readiness probe): the chart sets a liveness probe only and has no value for a readiness probe, so the controller fails Kyverno's `require-probes` (Phase 1 step 6.1), which requires a readiness and a liveness probe on every long-running container, and Checkov's `CKV_K8S_9`. The recommended option A adds a Kyverno exception, `argo-workflows-controller-require-probes`, and a baseline entry, a departure from step 6.1's probe rule that the operator decides.
- **PENDING the operator, decision 11** (`hostUsers`): Kyverno's `pod-host-users` matches only namespaces labeled `russetleaf.dev/application: "true"`, which neither `argo-workflows` nor `online-eval` carries, so nothing reports the controller as built. The decision is whether either namespace is an application namespace; the recommended option D labels `online-eval` only and sets `hostUsers: false` on the workflow pods through the `CronWorkflow`'s `podSpecPatch`, which waits on Phase 1 step 6.5's decision 3 for the user-namespace limit on `rl-onprem-cp03`.
- Kyverno's `pod-service-account-token` lists `argo-workflows/argo-workflows-workflow-controller` and `online-eval/online-eval-runner` among the service accounts that call the API server.
- The Prometheus endpoint: the cluster has no Pushgateway, so it is the `ConfigMap` exporter, built in `base/exporter.yaml` with its network policy in `base/networkpolicy.yaml` (where it runs is **PENDING the operator, decision 7**). Left to do, with the `CronWorkflow`: the `ConfigMap` `online-eval-metrics` itself and the runner's right to write it.
- The gateway's and MLflow's network policies admit `online-eval`.
- **The CRDs are covered by the existing grant, so nothing is pending:** the chart's CRDs are cluster-scoped, and Argo CD applies them with its own rights. The AppProject `platform` already allows every cluster kind (`clusterResourceWhitelist` with `group: "*"` and `kind: "*"`, [`bootstrap/onprem/projects.yaml`](../../bootstrap/onprem/projects.yaml) lines 79 to 81), as it does for the CRDs of cert-manager, External Secrets and the other platform charts, so no new permission is granted.
- The baseline `.checkov-manifests.baseline` gains the controller's findings and the exporter's (`CKV2_K8S_6` on the Pod `online-eval-exporter`) listed below.

The decisions are in the step's spec ([russetleaf-docs pull request #1141](https://github.com/russetleaf/russetleaf-docs/pull/1141) until it merges).

Until then, the folder is checked by rendering it directly:

```bash
mkdir -p /tmp/argo-workflows
helm template argo-workflows argo-workflows --repo https://argoproj.github.io/argo-helm --version 2.0.23 \
  --namespace argo-workflows --kube-version 1.36.8 --include-crds --api-versions monitoring.coreos.com/v1 \
  --values platform/argo-workflows/overlays/onprem/values.yaml > /tmp/argo-workflows/chart.yaml
kustomize build platform/argo-workflows/overlays/onprem > /tmp/argo-workflows/base.yaml
kubeconform -strict -summary -skip CustomResourceDefinition -kubernetes-version 1.36.8 \
  -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/c8d113b36f975e6aa942b34a80a2074d242dea08/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  /tmp/argo-workflows
checkov -d /tmp/argo-workflows --framework kubernetes --compact
```

kubeconform finds 22 resources valid (it skips the 8 CRDs). Checkov reports four findings, three on the controller's Deployment and one on the exporter's:

- `CKV_K8S_9` (no readiness probe): the chart has no value for one (above).
- `CKV_K8S_38` (service account token mounted): the controller calls the API server, so it needs its token.
- `CKV2_K8S_6` (no Kubernetes `NetworkPolicy`): the pod has the `CiliumNetworkPolicy` `argo-workflows-controller`, which Checkov does not read; the same finding is in `.checkov-manifests.baseline` for the platform's other Cilium-only components.
- `CKV2_K8S_6` on the Pod `online-eval-exporter`: the pod has the `CiliumNetworkPolicy` `online-eval-exporter`, which Checkov does not read, as for the controller.

## What is here

- `application.yaml`: the Application, not synced (above).
- `overlays/onprem/values.yaml`: the chart's values. A namespace install in `argo-workflows` (`singleNamespace: true`, which adds `--namespaced` and puts the chart's Role there) managing `online-eval` (`--managed-namespace=online-eval`), with no server, no workflow archive (MLflow keeps the record), the chart's minimal CRDs, images pinned by tag and digest, the restricted Pod Security profile, and workflow defaults: the runner's service account, `rl-onprem-cp03`, Kyverno's labels, and finished workflows kept 3 days after success and 7 after failure, with their succeeded pods deleted a day after they finish and their failed pods kept with the workflow, for `kubectl logs` (`podGC: OnPodSuccess`).
- `base/namespace.yaml`: the namespaces `argo-workflows` and `online-eval` at the `restricted` Pod Security level, with `env: prod`.
- `base/controller-rbac.yaml`: the controller's Role and RoleBinding in `online-eval`, which the chart does not write: the chart's own controller rules, less those that concern only the controller's namespace.
- `base/runner.yaml`: the workflow pods' service account `online-eval-runner`, whose Role lets the executor write only its `WorkflowTaskResult` objects.
- `base/networkpolicy.yaml`: only Prometheus reaches the controller, on its metrics port, and the controller reaches only the API server; the workflow pods reach DNS, the API server, the gateway, MLflow and WordPress; only Prometheus reaches the exporter, on its port 8080, and the exporter reaches nothing. Each policy has `enableDefaultDeny` off in both directions (Phase 1 spec 6.3, decision 1A), so nothing is dropped until step 6.3 enforces its policies; the pull request that removes those lines from step 6.3's policies removes them here too.
- `base/exporter.yaml`: the online evaluation's metrics exporter in `online-eval`, which serves the last successful run's `metrics.prom` from the `ConfigMap` `online-eval-metrics` at `/metrics` for its `ServiceMonitor` (where it runs is pending the operator, decision 7).
- `base/rules/`: the online evaluation's alerts and their `promtool` tests.
