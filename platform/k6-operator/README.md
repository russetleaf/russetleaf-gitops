# `platform/k6-operator`: load tests inside the cluster

The k6 Operator runs k6 load tests inside the cluster from `TestRun` objects (Phase 1 [step 5.9](https://docs.russetleaf.dev/specs/phase-1/5.9-performance-gate/); [ADR 1024](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1024-performance-and-stress-testing/)). The Application `k6-operator` (wave 5) renders Grafana's chart `k6-operator` 4.8.0 (`https://grafana.github.io/helm-charts`, `appVersion` 1.8.0) with `overlays/onprem/values.yaml` and adds this folder's own objects, in the namespace `k6-operator`. The tests themselves, their scripts and `TestRun`s, are in [`perf/`](../../perf/README.md).

## What is here

- `overlays/onprem/values.yaml`: the chart's values:
    - the namespace created by Argo CD with the `restricted` Pod Security label, not by the chart (`namespace.create: false`);
    - namespaced RBAC (`rbac.namespaced: true`), with which the chart sets `WATCH_NAMESPACE=k6-operator`, so the controller sees only the `TestRun`s in `k6-operator`;
    - requests and a memory limit, with the chart's default CPU limit removed ([ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/));
    - security contexts that meet the `restricted` profile, which the chart leaves empty;
    - the controller image by tag and digest.
- `base/networkpolicy.yaml`: a `CiliumNetworkPolicy` for each kind of pod in `k6-operator`: the runners reach only DNS, the public gateway (the `ingress` entity, port 80) and Prometheus's remote-write endpoint (9090), and accept only the starter's and the controller's calls on k6's API (6565); the initializer reaches nothing; the starter reaches DNS and the runners; the controller reaches DNS, the API server and the runners. The policies are at step 6.3's rollout stage (`enableDefaultDeny` off) until step 6.3 enforces them.

The chart also installs the `PrivateLoadZone` CRD, which needs a Grafana Cloud account and is not used: [ADR 1024](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1024-performance-and-stress-testing/) rules out hosted load testing.

## Checkov findings in the baseline (pending the operator)

The chart adds three findings for the controller to `.checkov-manifests.baseline`. They are pending the operator's decision under the chart baseline deviations spec ([russetleaf-docs #485](https://github.com/russetleaf/russetleaf-docs/pull/485)); none is accepted until then.

| Check | Requirement | Used only for | Controls |
|---|---|---|---|
| `CKV_K8S_11` (no CPU limit) on `Deployment` `k6-operator-controller-manager` | [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/) sets no CPU limits by default, because throttling slows a container even on an idle node; CPU limits are kept for the load generators | The controller only, which reconciles `TestRun`s and generates no load | A CPU request of 20m and a memory limit of 128Mi. The runners, which generate the load, have CPU limits (`perf/base/testrun.yaml`). |
| `CKV_K8S_38` (service account token mounted) on the same `Deployment` | The controller creates and watches Jobs, Pods and Services and reads `TestRun`s through the API server, so it needs its token | The API calls of its namespaced Role, in `k6-operator` only (`rbac.namespaced: true`, `WATCH_NAMESPACE=k6-operator`) | No ClusterRole. The `CiliumNetworkPolicy` `k6-operator` limits its egress to DNS, the API server on 6443 and the runners on 6565. Restricted Pod Security, a read-only root and no capabilities. |
| `CKV2_K8S_6` (no `NetworkPolicy`) on its Pod | Checkov reads only Kubernetes `NetworkPolicy` objects; the project writes `CiliumNetworkPolicy` ([step 6.3](https://docs.russetleaf.dev/specs/phase-1/6.3-network-policies/)) | Not an exception in practice: the Pod has a policy Checkov cannot see | `base/networkpolicy.yaml`'s `k6-operator` policy, enforced once step 6.3 turns on default deny |

## Before the first sync

The Application syncs only by hand until step 5.9 is built on the cluster. Before its first sync:

- step 6.1's registry allow-list includes the four images: `ghcr.io/grafana/k6-operator` (the controller and the starter) and `docker.io/grafana/k6` (the initializer and the runner);
- step 6.3's policy for Prometheus in `monitoring` admits the runners in `k6-operator` on 9090;
- step 6.3's policy on the public gateway (`network-policies-gateway`) admits the runners in `k6-operator` as a source beside `cloudflared`, since the tests reach the site through the gateway inside the cluster, never through Cloudflare;
- the regression gate in `staging-test`, which runs these tests, waits on the operator's answer to step 5.9's decision 1 (how the gate measures each run).

## Checks after the sync

From the workstation with the WireGuard tunnel up and the operator's kubeconfig; they change nothing:

```bash
kubectl get namespace k6-operator --show-labels
kubectl -n k6-operator get deployment k6-operator-controller-manager
kubectl -n k6-operator get deployment k6-operator-controller-manager -o jsonpath='{.spec.template.spec.containers[0].env}{"\n"}'
kubectl -n k6-operator get ciliumnetworkpolicies
```

Expected: the namespace's labels include `pod-security.kubernetes.io/enforce=restricted`; the Deployment shows `1/1` ready; its environment names `WATCH_NAMESPACE` with the value `k6-operator`; and the four policies `k6-initializer`, `k6-operator`, `k6-runner` and `k6-starter` are listed.
