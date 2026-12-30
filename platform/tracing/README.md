# Tracing (Tempo)

Grafana Tempo in single-binary mode, from the community `tempo` chart, storing spans from Alloy's OTLP pipeline in the Tempo bucket for 3 days (step 7.4; [russetleaf-docs spec 7.4](https://docs.russetleaf.dev/specs/phase-1/7.4-tracing-tempo/)). The chart, the plaintext hop from Alloy and the span filters wait on that spec's pending decisions 1, 4, 5 and 6.

## Checkov baseline

The chart adds one finding to `.checkov-manifests.baseline`. It is a controlled deviation, accepted or refused by the operator under the [chart baseline deviations spec](https://github.com/russetleaf/russetleaf-docs/blob/main/docs/specs/phase-1/chart-baseline-deviations.md) (merged in [russetleaf-docs pull request #663](https://github.com/russetleaf/russetleaf-docs/pull/663); its decisions pending).

| Finding | Requirement | Used only for | Controls that limit it |
| --- | --- | --- | --- |
| `CKV2_K8S_6` (no `NetworkPolicy` selects the pod) on the Tempo pod | Checkov reads only Kubernetes `NetworkPolicy` objects, and the design writes `CiliumNetworkPolicy` objects only ("CiliumNetworkPolicies, not plain NetworkPolicies", Phase 1 design); the Tempo pod's policy is one of those, so no narrower way exists to clear the finding without a second, plain policy the design rules out | The Tempo pod in `tracing`, selected by `app.kubernetes.io/name: tempo` and `app.kubernetes.io/instance: tempo`; no other pod | `base/networkpolicy.yaml`'s `tracing-tempo` admits only Alloy from `logging-host` on 4317, Grafana and Prometheus from `monitoring` on 3200, Tempo's own pod on 3200, 9095 and 7946, and the node on 3200 for the kubelet's probes; Tempo has no HTTPRoute or hostname; the namespace enforces Pod Security `restricted`, and the pod runs as user 10001 with a read-only root file system, all capabilities dropped, `RuntimeDefault` seccomp and no service account token. Residual: the policy is ingress only, so Tempo's egress stays open until step 6.3's default-deny policies add its egress rules |
