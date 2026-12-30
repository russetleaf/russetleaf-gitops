# `platform/argo-workflows`: the online evaluation's workflow engine

The Argo Workflows controller, with no Argo Server ([Phase 2 step 4.6](https://docs.russetleaf.dev/specs/phase-2/4.6-online-evaluation-and-drift/); [ADR 2001](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2001-mlops-lifecycle/)): it runs the daily `CronWorkflow` `online-eval-daily`, which scores a sample of the day's summaries, compares the day's posts with the evaluation set, and logs the results to MLflow and Prometheus. The controller and the workflow pods run in the namespace `online-eval` on `rl-onprem-cp03`.

## Draft status

This folder is a draft built ahead of the step. **No Application syncs it:** the Application `argo-workflows` is kept as `application.yaml` in this folder, where neither the root Application (which syncs `bootstrap/onprem/` only) nor any other reads it, and `base/kustomization.yaml` does not list it; `tools/render_manifests.py`, which renders only the Applications in `bootstrap/onprem/`, does not include it. The alerts in `base/rules/` are already tested in CI, since `tools/test_alert_rules.py` reads every `platform/*/base/rules` folder.

### To sync

The step moves `application.yaml` to `bootstrap/onprem/argo-workflows.yaml` and adds the AppProject `platform`'s destination for `online-eval` once these are done. Each item marked PENDING waits on the operator or on the cluster:

- **PENDING the operator, the controller's namespace:** the spec puts the controller in a namespace of its own, `argo-workflows`, apart from the managed namespace, as the Argo Workflows [security page](https://argo-workflows.readthedocs.io/en/latest/security/) advises ("In a namespace-install the managed namespace should therefore not be the controller's namespace."). This build follows the chart's supported namespace install instead (`singleNamespace: true`, the release in `online-eval`, the chart's Role and RoleBinding there), so the controller and the workflows share one namespace. That departs from the spec and from that sentence, and it goes to the operator as a decision before it is recorded as accepted.
- **PENDING the operator, decision 1** (the Argo Server): `server.enabled: false` follows its recommended option A; option B or C adds the server, its route and its threat-model entry.
- **PENDING the operator, decision 2** (WordPress access): the egress rule to WordPress in `base/networkpolicy.yaml` follows option A; the option chosen also brings the `ExternalSecret` for the reader's password and the namespace's `russetleaf.dev/external-secrets` label, and WordPress's own policy admits `online-eval`.
- **PENDING measurement on the cluster, the memory budget:** the controller's and the executor's requests and limits in `overlays/onprem/values.yaml` are placeholders. They are set from `kubectl top` after the first runs, and `rl-onprem-cp03`'s memory is checked against the Phase 2 design's [memory budget](https://docs.russetleaf.dev/phase-2-ai-mlops/design/#memory-budget), whose table records the result.
- **PENDING, Kyverno's registry list:** the policy `restrict-image-registries` (Phase 1 step 6.1) does not list `quay.io/argoproj/`, which the controller's and the executor's images come from.
- **PENDING, the controller's readiness probe:** the chart sets a liveness probe only and has no value for a readiness probe, so Kyverno's `require-probes` and Checkov's `CKV_K8S_9` report the controller. The fix is upstream in the chart, or an exception for the image.
- **PENDING, `hostUsers`:** the chart has no value for `hostUsers`, so Kyverno's `pod-host-users` reports the controller; the workflow pods' setting is checked with the workflow's own pod spec.
- Kyverno's `pod-service-account-token` lists `online-eval/argo-workflows-workflow-controller` and `online-eval/online-eval-runner` among the service accounts that call the API server.
- The Prometheus endpoint (the Pushgateway, if the cluster has one, or the `ConfigMap` exporter) is built, with its egress rule in `base/networkpolicy.yaml` and, for the exporter, the runner's right to write its `ConfigMap`.
- The gateway's and MLflow's network policies admit `online-eval`.
- **The CRDs need admin rights:** the chart's CRDs are cluster-scoped, and Argo CD applies them with its own cluster-admin rights; the AppProject `platform` allows every cluster kind.
- The baseline `.checkov-manifests.baseline` gains the controller's findings listed below.

Until then, the folder is checked by rendering it directly:

```bash
mkdir -p /tmp/argo-workflows
helm template argo-workflows argo-workflows --repo https://argoproj.github.io/argo-helm --version 2.0.23 \
  --namespace online-eval --kube-version 1.36.8 --include-crds \
  --values platform/argo-workflows/overlays/onprem/values.yaml > /tmp/argo-workflows/chart.yaml
kustomize build platform/argo-workflows/overlays/onprem > /tmp/argo-workflows/base.yaml
kubeconform -strict -summary -skip CustomResourceDefinition -kubernetes-version 1.36.8 \
  -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/c8d113b36f975e6aa942b34a80a2074d242dea08/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  /tmp/argo-workflows
checkov -d /tmp/argo-workflows --framework kubernetes --compact
```

kubeconform finds 12 resources valid (it skips the 8 CRDs). Checkov reports three findings, all on the controller's Deployment:

- `CKV_K8S_9` (no readiness probe): the chart has no value for one (above).
- `CKV_K8S_38` (service account token mounted): the controller calls the API server, so it needs its token.
- `CKV2_K8S_6` (no Kubernetes `NetworkPolicy`): the pod has the `CiliumNetworkPolicy` `argo-workflows-controller`, which Checkov does not read; the same finding is in `.checkov-manifests.baseline` for the platform's other Cilium-only components.

## What is here

- `application.yaml`: the Application, not synced (above).
- `overlays/onprem/values.yaml`: the chart's values. A namespace install in `online-eval` with no server, no workflow archive (MLflow keeps the record), the chart's minimal CRDs, images pinned by tag and digest, the restricted Pod Security profile, and workflow defaults: the runner's service account, `rl-onprem-cp03`, Kyverno's labels, and finished workflows kept 3 days after success and 7 after failure.
- `base/namespace.yaml`: the namespace `online-eval` at the `restricted` Pod Security level, with `env: prod`.
- `base/runner.yaml`: the workflow pods' service account `online-eval-runner`, whose Role lets the executor write only its `WorkflowTaskResult` objects.
- `base/networkpolicy.yaml`: the controller reaches only the API server; the workflow pods reach DNS, the API server, the gateway, MLflow and WordPress.
- `base/rules/`: the online evaluation's alerts and their `promtool` tests.
