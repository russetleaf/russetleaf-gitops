# platform/logging-aws

A second Alloy, which receives the organization's security events that Firehose `rl-org-security-events` pushes from Security Tooling to `aws-events.russetleaf.dev`, and writes them to Loki's `security` tenant as `job=aws-guardduty` or `job=aws-cloudtrail` ([step 7.15 spec](https://docs.russetleaf.dev/specs/phase-1/7.15-security-detections/), decision 1: A; threat model boundary B15). The AWS side is `envs/security/security-events.tf` in `russetleaf-infra`.

## Files

- `overlays/onprem/values.yaml`: Alloy's chart as a one-replica Deployment, in the namespace `logging-aws` at the `restricted` Pod Security level, as user 65534, with no host access, no service-account token and no AWS key; its pipeline, `loki.source.awsfirehose` on port 8080.
- `base/externalsecret.yaml`: Firehose's access key, from `rl/onprem/logging-aws/firehose-access-key`, mounted as a file.
- `base/networkpolicy.yaml`: the Gateway's Envoy on 8080, Prometheus on 12345, and the node's probes on 12345 only.
- `base/route.yaml`: the HTTPRoute `alloy`, which routes only `POST /awsfirehose/api/v1/push`. It is marked `PENDING` on step 7.15's decision 6 (how Cloudflare Access admits Firehose), pending the operator.

The Application `logging-aws` (`bootstrap/onprem/logging-aws.yaml`) is synced by hand, with no automated sync, until decision 6 is answered; the change that answers it adds `automated` with prune and self-heal.

## Checkov baseline entries

The rendered Deployment has five Checkov findings in `.checkov-manifests.baseline`. Four are the same findings `logging-host`'s Alloy has there; the fifth, `CKV_K8S_11`, is the one many of the project's other workloads have there. Each is **pending the operator** under the chart-baseline decision, which settles how the charts' accepted findings are recorded. Until then, each entry's requirement, scope and controls are recorded here (`AGENTS.md`, "Accepted deviations are recorded as controlled"):

| Check | Requirement (why the finding stays) | Used only for | Controls that limit it |
|---|---|---|---|
| `CKV_K8S_11`, CPU limits | [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/) sets no CPU limit by default, since a CPU limit throttles a container even when the node has idle CPU. Alloy's own container has one, 500m, since it receives requests from the internet and a flood must not take the CPU etcd and the platform need on its node (the threat model's B15 denial-of-service row counts it); that limit is itself **pending the operator** as a departure from the ADR, whose list of workloads allowed a CPU limit does not include this Alloy (the same question as decision 3 of the Phase 3 step 2.2 spec, in [`russetleaf-docs` pull request #636](https://github.com/russetleaf/russetleaf-docs/pull/636)), and is marked `PENDING` in `overlays/onprem/values.yaml`; the Config Reloader sidecar receives none, so no neighbor needs protecting from it | The Config Reloader container of this Deployment | Its CPU request (10m) weights it under contention; its memory limit (100Mi); it only reloads Alloy's configuration file; one replica |
| `CKV_K8S_8`, liveness probe | The chart's Config Reloader sidecar (`prometheus-config-reloader`) has no probe setting in the chart; Alloy's own container has one, on `/-/ready` | The Config Reloader container of this Deployment | The Config Reloader runs as 65534 with no capabilities and a read-only root filesystem; Alloy's liveness probe restarts the pod when Alloy stops serving |
| `CKV_K8S_9`, readiness probe | The same sidecar, which serves no traffic | The Config Reloader container of this Deployment | The Service sends traffic only to Alloy's port 8080, whose container has the chart's readiness probe |
| `CKV_K8S_38`, service-account token | The chart turns the token off on the ServiceAccount (`serviceAccount.automountServiceAccountToken: false`), not in the pod spec, which Checkov reads | This Deployment | No token is mounted, since the pod inherits the ServiceAccount's setting; `rbac.create: false`, so the account has no rights |
| `CKV2_K8S_6`, network policy | The project's policies are CiliumNetworkPolicies, which Checkov does not count as a NetworkPolicy | This pod | `base/networkpolicy.yaml` admits only the Gateway's Envoy on 8080, Prometheus on 12345 and the node's probes on 12345 |
