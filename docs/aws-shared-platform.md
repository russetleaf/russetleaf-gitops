# The shared platform on AWS

The shared platform components run on `rl-use1`, the EKS cluster of aws.russetleaf.dev, from the same files as on `rl-onprem`, with an `overlays/aws` that changes only what AWS needs ([Phase 3 plan, step 2.4](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/plan/#step-24-shared-platform-services-on-aws); [spec](https://docs.russetleaf.dev/specs/phase-3/2.4-shared-platform-overlays/)). Each component's Application is in `bootstrap/aws/`; the root Application, the AppProjects and the `prometheus-operator-crds` Application come from Phase 3 step 2.1, and the sync waves follow its spec's wave table (cert-manager and External Secrets at -3; trust-manager, the internal CA and ExternalDNS at -2; monitoring at -1), so until then CI renders and checks these Applications and no cluster syncs them.

## The rule for every overlay

A chart's on-premises values, `platform/<component>/overlays/onprem/values.yaml`, are what both sites share: the AWS Application lists that file first and `overlays/aws/values.yaml` after it, which holds only the AWS changes, as Phase 3 step 1.8 does for Argo CD. A folder of manifests has its `overlays/aws/kustomization.yaml` include `../../base` and patch only what differs. Anything else that differs is a change to the shared file, sent through Phase 1's environments first, as the plan's "Change the AWS overlay only" says.

Helm merges maps and replaces lists, and cannot remove a key that an earlier value file sets. So an on-premises setting that AWS must not have lives in a value file that only `rl-onprem`'s Application lists: `platform/monitoring/overlays/onprem/placement-values.yaml` holds the node `role=main` and the `local-path` volumes of Prometheus and Alertmanager. Moving them there changed nothing in what `rl-onprem` renders (checked by comparing the rendered `monitoring.yaml` before and after).

## What is here

| Component | Application | What AWS changes |
| --------- | ----------- | ---------------- |
| Cilium | `cilium` | Its own values, `platform/cilium/overlays/aws/values.yaml`: Argo CD takes over the release that `russetleaf-infra` installs in step 1.4, with the same chaining values (`cni.chainingMode: aws-cni`, `routingMode: native`, WireGuard), at the same chart version, 1.20.6, plus the metrics, Hubble's metric set and the Hubble UI that step 1.4 left off. No automated sync, as on premises. |
| The Prometheus Operator's CRDs | `prometheus-operator-crds` | Nothing: the on-premises chart and version. Its Application, `bootstrap/aws/prometheus-operator-crds.yaml` (wave -6), is Phase 3 step 2.1's, in russetleaf-gitops pull request #95, not this change. |
| External Secrets | `external-secrets` | Nothing in the chart's values: Pod Identity needs none. |
| The AWS store | `external-secrets-aws` | PENDING the operator, a departure from the step 2.1 spec, whose Approach 5 leaves `external-secrets-aws` out on EKS (see "What waits for the operator"). `platform/external-secrets-aws/overlays/aws`: the `ClusterSecretStore` `external-secrets-aws` with no `auth` block, so External Secrets signs in with its pod's Pod Identity role, `rl-aws-external-secrets-read` (step 1.7); no key and no bootstrap Secret. |
| cert-manager and trust-manager | `cert-manager`, `trust-manager` | Nothing. |
| The internal CA | `internal-ca` | `platform/internal-ca/overlays/aws`: the root's and the intermediate's common names name `rl-use1`. The root is made at each `demo-up` and dies with the cluster; nothing outside the cluster trusts it, so it has no copy in Bitwarden. |
| Monitoring | `monitoring` | `platform/monitoring/overlays/aws`: external labels `site=aws` and `cluster=rl-use1`; Alertmanager's routes to `#rl-aws-alerts` and `#rl-critical`, the shared `#rl-security`, `#rl-mlops`, `#rl-costs` and `#rl-deploys` routes, and the `Watchdog` to this site's own heartbeat check, with no staging route; no remote-write receiver; no etcd, controller manager or scheduler jobs, rules or dashboards, since EKS runs them out of reach, and no control-plane agent; Grafana's `root_url` the port-forwarded address; the blackbox probe `site` pointed at WordPress's in-cluster Service with aws.russetleaf.dev's `Host` header; Alertmanager's and Grafana's Secrets from Secrets Manager. |

ExternalDNS's ServiceMonitor is on too, now that the Prometheus Operator's CRDs exist on EKS.

Grafana, Prometheus and the Hubble UI are reached by `kubectl port-forward` only, with the view or edit access entry of Phase 3 step 1.4:

```bash
kubectl --context rl-use1 -n monitoring port-forward svc/monitoring-grafana 3000:80
kubectl --context rl-use1 -n kube-system port-forward svc/hubble-ui 12000:80
```

Grafana is then at `http://localhost:3000` and the Hubble UI at `http://localhost:12000`.

## What waits for the operator

- **The store's Application on EKS,** a departure from the step 2.1 spec: its Approach 5 lists `external-secrets-aws` as left out on EKS, and its wave table has no Application for a store, but the `ExternalSecret`s of `monitoring` on `rl-use1` need a `ClusterSecretStore`. The Application `external-secrets-aws` (wave -2, after External Secrets at -3) is kept and marked PENDING until the operator decides whether it stays or the store moves into the `external-secrets` Application.
- **Tempo's mode on EKS,** decision 1 of the step 2.4 spec: nothing is built for tracing until it is answered. Tempo's `base/` is not on `main` either (Phase 1 step 7.4, russetleaf-gitops pull request #71).
- **The CloudWatch part of monitoring,** decision 6 of the step 0.2 spec: no CloudWatch data source in Grafana and no `AnalysisTemplate` `wordpress-cloudwatch` until it is answered; the place for the data source is marked in `platform/monitoring/overlays/aws/values.yaml`.
- **WireGuard between the EKS nodes,** decision 9 of the step 1.4 spec: on in `platform/cilium/overlays/aws/values.yaml`, as `russetleaf-infra`'s `wireguard_enabled` is by default; if the answer turns it off, both change together.

## What waits for other steps

- **Components whose `base/` is not on `main` yet,** each overlaid once its pull request is merged: Kyverno, its policies and Policy Reporter (Phase 1 step 6.1, #48), with the registry allow-list for the EKS add-on registries and `public.ecr.aws` and the `PolicyException`s for `aws-node`, `kube-proxy`, the EBS CSI node agent, the Pod Identity agent, Cilium, Falco and Alloy; Loki and Alloy (step 4.6, #62); Tempo (step 7.4, #71); Falco and Falcosidekick (step 7.1, #84); Trivy Operator (step 7.2, #85); OpenCost (step 7.3, #72); the CiliumNetworkPolicies (step 6.3, #59), with WordPress's AWS destinations; Argo Rollouts and its notifications (Phase 1 stage 5).
- **`russetleaf-infra` (Phase 3 step 1.7 and this step):** the three Secrets Manager entries that Alertmanager and Grafana read, `rl/aws/monitoring/slack-bot-token`, `rl/aws/monitoring/heartbeat-url` and `rl/aws/monitoring/grafana-admin` (the JSON fields `admin-user` and `admin-password`), the form of the on-premises entries; and the Pod Identity roles for Loki, Tempo and the CloudWatch reads.
- **The heartbeat check** of `rl-use1`'s Alertmanager: its setup steps go into the Slack and outside monitoring guide in `russetleaf-docs` before its hand-off; step 5.1 pauses it at `demo-down`.
- **Step 3.1:** the WordPress Service's name, which the probe `site` assumes is `wordpress` in the namespace `wordpress`; [step 3.1's overlay](../apps/wordpress/overlays/aws/README.md) keeps both (`fullnameOverride: wordpress`, and the Application's namespace `wordpress`).
- **Step 2.1:** the AWS `platform` AppProject must list these charts' repositories and namespaces, as the on-premises project does.

## Governance

The build's documentation in `russetleaf-docs` follows the spec's "Governance" item: the statement of applicability (the store's Pod Identity sign-in, monitoring and the exceptions once Kyverno is overlaid), and the cryptography inventory, which gains the internal CA on a second cluster with a root made at each `demo-up` and WireGuard between the EKS nodes by decision 9 of the step 1.4 spec.

## Checks

`tools/render_manifests.py` renders each Application into `rendered/aws/`, which CI's manifests job checks with kubeconform and Checkov. The Cilium chart's findings on AWS are the same kinds as on premises, under the chart version 1.20.6's resource names, and are in `.checkov-manifests.baseline` under `/rendered/aws/cilium.yaml`, pending under the chart baseline deviations spec (russetleaf-docs pull request #485), with the on-premises chart entries: `CKV2_K8S_6` on the agent, Envoy, the operator, Hubble Relay, the Hubble UI and the certificate Job, whose CiliumNetworkPolicies are step 6.3's; and on the Hubble certificate Job, `CKV_K8S_10`, `CKV_K8S_11`, `CKV_K8S_12`, `CKV_K8S_13`, `CKV_K8S_22`, `CKV_K8S_23`, `CKV_K8S_38` and `CKV_K8S_40`, the chart's defaults for a short-lived Job that writes Hubble's certificates through the API. The other AWS Applications add no finding beyond the on-premises ones.
