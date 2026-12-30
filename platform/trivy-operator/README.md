# `platform/trivy-operator`: vulnerability and compliance reports on rl-onprem

Trivy Operator scans every workload in the cluster and keeps its results as Kubernetes objects, and builds the cluster's compliance reports (Phase 1 [step 7.2](https://docs.russetleaf.dev/specs/phase-1/7.2-trivy-kubescape-hardening/)): the chart `trivy-operator` 0.39.0 (`https://aquasecurity.github.io/helm-charts/`), Trivy Operator 0.37.0 with Trivy 0.77.0, one replica in the namespace `trivy-operator`, which enforces the `restricted` Pod Security level. The Application `trivy-operator` (wave 4, after `monitoring`, whose namespace holds its dashboard) renders the chart with `overlays/onprem/values.yaml`.

## What is here

- `overlays/onprem/values.yaml`: the chart's values:
    - the reports: vulnerability, configuration audit, RBAC assessment and exposed secrets for every workload (the chart's defaults), and the cluster compliance reports for the NSA hardening guidance and the Pod Security Standards' baseline and restricted profiles, rebuilt every 6 hours ([spec](https://docs.russetleaf.dev/specs/phase-1/7.2-trivy-kubescape-hardening/) decision 3, option A, its recommendation, `PENDING` the operator); the chart's older CIS specification is left out, since kube-bench runs CIS 1.10 ([`platform/kube-bench`](../kube-bench/README.md));
    - the metrics: the chart's `ServiceMonitor`, with `trivy_cluster_compliance` and the findings metrics, and the high-cardinality per-control and per-ID metrics off;
    - at most two scan Jobs at once, each within Trivy's 500M memory limit, and the operator and its scan Jobs kept off `rl-onprem-cp02`, the Phase 2 LLM node;
    - no CPU limits ([ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/)): none on the operator, and the chart's 500m on the scan Jobs removed; memory limits on both;
    - the infrastructure assessment off (see below);
    - `operator.accessGlobalSecretsAndServiceAccount: false`, so the operator's ClusterRole has none of the chart's three extra rules: `create`, `get` and `update` on Secrets outside its namespace, `get` on every ServiceAccount (`serviceaccounts`) and `get` on `nodes/proxy`. The chart grants them only to read workloads' image pull secrets, through their ServiceAccounts, for private registries, and every image here is public. **Pending the operator:** a change to a credential's permissions, it waits on [decision 8](https://docs.russetleaf.dev/specs/phase-1/7.2-trivy-kubescape-hardening/#decisions) of the step 7.2 spec (Trivy Operator's cluster-wide rights on Secrets, ServiceAccounts and `nodes/proxy`), and is built as `false` until that decision is answered;
    - every pod as UID 65534 with the `RuntimeDefault` seccomp profile, every capability dropped and a read-only root file system; images by tag and digest from Docker Hub (`docker.io/aquasec`), already the source of other images here, rather than the chart's default `mirror.gcr.io` (the digests are the same on both), which Renovate updates with the chart;
    - Trivy's vulnerability databases still from the chart's default, `mirror.gcr.io/aquasec/trivy-db` and `trivy-java-db`, until the step 7.2 spec's pending [decision 7](https://docs.russetleaf.dev/specs/phase-1/7.2-trivy-kubescape-hardening/#decisions) sets where they come from (Docker Hub's anonymous pull limit against a new registry).
- `overlays/onprem/kustomization.yaml`: the folder's own objects, from `base/`.
- `base/rules/trivy-operator.yaml`: the alert `ComplianceFailuresIncreased` (team `security`, to `#rl-security`): a compliance report has more failing controls than 24 hours earlier; its runbook is [`docs/runbooks/ComplianceFailuresIncreased.md`](../../docs/runbooks/ComplianceFailuresIncreased.md) and its `promtool` test is in `base/rules/tests/`.
- `base/dashboards/compliance.json`: the Grafana dashboard **Compliance** (`rl-compliance`): Trivy's failing and passing controls per report, kube-bench's totals from Loki, and the image vulnerabilities by severity, with a `cluster` variable for Phase 3's EKS cluster; as the ConfigMap `trivy-operator-dashboards` in `monitoring`.

## Reading the reports

```bash
kubectl get vulnerabilityreports,configauditreports -A
kubectl get clustercompliancereports -o custom-columns=NAME:.metadata.name,TITLE:.spec.compliance.title,FAIL:.status.summary.failCount,PASS:.status.summary.passCount
```

## Not yet here

- **The infrastructure assessment** (`operator.infraAssessmentScannerEnabled`): its node-collector Job mounts the nodes' `/etc/kubernetes`, `/var/lib/etcd`, `/var/lib/kubelet`, `/etc/systemd` and other host paths, which the namespace's `restricted` level refuses and which Talos does not keep where the collector looks (the same reason kube-bench skips the file checks). Turning it on would need a privileged namespace that step 6.1's list does not have; it is pending the step 7.2 spec's [decision 6](https://docs.russetleaf.dev/specs/phase-1/7.2-trivy-kubescape-hardening/#decisions).
- **The allowed registries:** step 6.1's `restrict-image-registries` and `backstop-allowed-registries` lists (russetleaf-gitops pull request #48, not merged) need `docker.io/aquasec/trivy-operator` and `docker.io/aquasec/trivy` before their policies move from Audit to Deny.
- **The names on the cluster:** the metric's labels and the compliance reports' titles are read from Trivy Operator 0.37.0's source and chart; the first sync confirms them, and the dashboard's kube-bench panel needs step 4.6's Loki.
