# `platform/llm-gateway`: the LiteLLM gateway

The in-cluster LiteLLM proxy that every model call in `rl-onprem` goes through ([Phase 2 step 2.2](https://docs.russetleaf.dev/specs/phase-2/2.2-litellm-gateway/); [ADR 2002](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2002-summary-pipeline-architecture/)): an OpenAI-compatible API that routes to Claude Haiku 5.5 and Amazon Nova Lite on Amazon Bedrock with the scoped Bedrock key, a key, a budget and rate limits per calling application, and Prometheus metrics, so that no caller holds a model provider's credential.

## Draft status

This folder is a draft built ahead of the step. **No Application syncs it:** the Application `llm-gateway` is kept as `application.yaml` in this folder, where neither the root Application (which syncs `bootstrap/onprem/` only) nor any other reads it, and `base/kustomization.yaml` does not list it; `tools/render_manifests.py`, which renders only the Applications in `bootstrap/onprem/`, does not include it.

### To sync

The step moves `application.yaml` to `bootstrap/onprem/llm-gateway.yaml` and adds the AppProject `platform`'s destination for `llm-gateway` once these are done:

- the operator answers the spec's decisions 1 to 4 (below);
- under decision 2 A, `platform/cloudnative-pg/` (the operator, brought forward from Phase 1 step 8.3) is built and synced at an earlier wave;
- step 1.2 creates the scoped Bedrock key at `rl/onprem/llm-gateway/aws-bedrock` (properties `access_key_id` and `secret_access_key`), and the operator writes the master key and the salt key to `rl/onprem/llm-gateway/master-key` and `rl/onprem/llm-gateway/salt-key` from their own terminal, with the lengths the account sign-in guide's table gives them first;
- the Kyverno policy `restrict-image-registries` (Phase 1 step 6.1) lists `ghcr.io/berriai/litellm` and, under decision 2 A, `ghcr.io/cloudnative-pg/`, which its allowed list does not yet hold;
- the per-app keys, and under decision 4 C the metrics key, are created through a port-forward once the gateway runs (the commands below, checked by the verifier before they are handed over).

Until then, the folder is checked by rendering it directly:

```bash
mkdir -p /tmp/llm-gateway
kustomize build platform/llm-gateway/overlays/onprem > /tmp/llm-gateway/llm-gateway.yaml
kubeconform -strict -summary -skip CustomResourceDefinition -kubernetes-version 1.36.8 \
  -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/c8d113b36f975e6aa942b34a80a2074d242dea08/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  /tmp/llm-gateway
checkov -d /tmp/llm-gateway --framework kubernetes --compact
```

kubeconform finds 13 resources valid. Checkov reports two findings:

- `CKV2_K8S_6` (no Kubernetes `NetworkPolicy`): the pod has the `CiliumNetworkPolicy` `llm-gateway`, which Checkov does not read; the same finding is in `.checkov-manifests.baseline` for the platform's other Cilium-only components.
- `CKV_K8S_35` (Secrets as environment variables): LiteLLM reads `LITELLM_MASTER_KEY`, `LITELLM_SALT_KEY` and `DATABASE_URL` only from its environment; the Bedrock key, which boto3 can read from a file, is mounted as a file. **The controls that limit this deviation are PENDING the operator:** the step 2.2 spec gives none, so the entry is not accepted before the operator decides it, with the requirement, its scope and its limiting controls stated as `AGENTS.md`'s rule "Accepted deviations are recorded as controlled" asks.

Both go into the baseline when the Application moves to `bootstrap/onprem/`.

## What is here

- `base/namespace.yaml`: the namespace `llm-gateway` at the `restricted` Pod Security level, with `env: prod`, `russetleaf.dev/external-secrets: "true"` and `russetleaf.dev/internal-ca: "true"` (trust-manager's `internal-ca-bundle`), never pruned while the database lives in it.
- `base/externalsecrets.yaml`: the Bedrock key (written as an AWS shared credentials file and mounted as a file), the master key, the salt key and the metrics key, each under `rl/onprem/llm-gateway/`, as Kyverno's `externalsecret-key-prefix` asks.
- `base/config.yaml`, made into the ConfigMap `litellm-config`: the model groups `summarizer` (the group the summarizer calls: Claude Haiku, deployment ID `summarizer-haiku`, the summarizer's price-table key), `summarizer-haiku` (Claude Haiku only, deployment ID `summarizer-haiku-only`) and `summarizer-nova` (Amazon Nova Lite only), with Claude Haiku as `bedrock/converse/us.anthropic.claude-haiku-5-5` (step 1.2's decision 1 A) and Amazon Nova Lite as `bedrock/converse/amazon.nova-lite-v1:0`, both in `us-east-1`; the Prometheus callback; `turn_off_message_logging: true`; no OpenTelemetry callback until step 5.2; no `upperbound_key_generate_params`.
- `base/deployment.yaml`: `litellm`, one replica with one worker, as UID 65532 with a read-only root file system (an `emptyDir` for the migrations, the UI, its assets, the cache and `/tmp`), no capabilities, the runtime's seccomp profile and no service-account token; start-up, liveness and readiness probes on `/health/liveliness` and `/health/readiness`.
- `base/service.yaml`: `litellm`, ClusterIP, port 4000 named `http` (`http://litellm.llm-gateway:4000`).
- `base/servicemonitor.yaml`: the job `litellm`, sending the metrics key.
- `base/networkpolicy.yaml`: `llm-gateway` (in: the summarizers' namespaces, `actions-runner-controller-runners` and Prometheus on 4000; out: DNS, `bedrock-runtime.us-east-1.amazonaws.com` on 443 and the database) and `llm-gateway-db`.
- `base/database.yaml`: the CloudNativePG `Cluster` `llm-gateway-db` (decision 2 A), with its server certificate from the internal CA (the cert-manager `Certificate` `llm-gateway-db-server`, given as `serverTLSSecret` and `serverCASecret`), as [ADR 1043](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/) asks.
- The image, `ghcr.io/berriai/litellm` `v1.115.1`, pinned by tag and digest in `base/kustomization.yaml`; `renovate.json` limits it to `v<x>.<y>.<z>` release tags and never auto-merges it.

## Pending decisions

Each is marked `PENDING` in the manifests. Decisions 1 to 3 are built as the spec's recommended option; decision 4 is not: it is built as option C (a metrics key), while the spec recommends option A, as its entry below says.

- **Decision 1, how LiteLLM is taken in as a supplier:** option A. The image is LiteLLM's published proxy image only, pinned by digest: `v1.115.1`, released on 2026-12-25, four days before this draft; outside the vulnerable ranges of every LiteLLM GitHub security advisory read on 2026-12-29; its keyless cosign signature verified against `https://github.com/BerriAI/project-releaser/.github/workflows/release.yml@refs/heads/main` (issuer `https://token.actions.githubusercontent.com`). Renovate's rule has no auto-merge, a label for the waiting period and the checks in its pull request's body. The Kyverno `verifyImages` rule with LiteLLM's identity is step 5.1's. Options B and C replace the image.
- **Decision 2, where LiteLLM keeps its keys and spend:** option A, the CloudNativePG cluster `llm-gateway-db`, one instance, TLS required (`hostnossl all all all reject`), the server's certificate from the internal CA and verified by the client (`sslmode=require&sslcert=/etc/internal-ca/ca.crt&sslaccept=strict` in `DATABASE_URL`, the form Prisma takes, since it has no `verify-full`), no backup. Under option B, `base/database.yaml`, the network policy `llm-gateway-db`, its egress rule, `DB_URI` and `DATABASE_URL` in the Deployment and `database_url` in `base/config.yaml` are removed, and a second Deployment serves staging.
- **Decision 3, the spending limit on each key:** option A, monthly budgets of $3 (`post-summarizer`), $0.50 (`post-summarizer-staging`) and $1.50 (`llm-evaluation`), each with `budget_duration: 30d`. The budgets are set in the key commands below, not in this folder.
- **Decision 4, how Prometheus authenticates to LiteLLM's metrics** ([spec, decision 4](https://github.com/russetleaf/russetleaf-docs/blob/main/docs/specs/phase-2/2.2-litellm-gateway.md#decisions), added in [russetleaf-docs pull request #718](https://github.com/russetleaf/russetleaf-docs/pull/718)): LiteLLM serves `/metrics` on the proxy port only with a key from v1.85.0. The spec recommends option A, LiteLLM's dedicated metrics port with no credential, reachable only from Prometheus, and no metrics key. This draft still builds option C, a metrics key of its own (`require_auth_for_metrics_endpoint: true`, Prometheus's key at `rl/onprem/llm-gateway/metrics-key`, with no model access and a zero budget), written before the brief; it is changed to the answer once the operator decides. Under option A, the `ExternalSecret` `llm-gateway-metrics-key` and the `ServiceMonitor`'s `authorization` are removed, and the metrics port is added to the Deployment, the Service and the network policy.

## The per-app keys

Created by the operator in their own terminal, signed in to `russetleaf-onprem` with the `admin` permission set (profile `rl-onprem-admin`), through a `kubectl port-forward` to `svc/litellm`, with the master key read from Secrets Manager into a variable and each call's `key` field piped straight into `aws secretsmanager put-secret-value`, so no key reaches the screen or a session (spec, Approach, "Per-app keys"). The keys and where each is written:

| Key alias | Secrets Manager entry | Budget (decision 3 A) | `rpm_limit` |
|---|---|---|---|
| `llm-evaluation` | `rl/onprem/actions-runner-controller-runners/llm-gateway-key` | $1.50, `30d` | 10 |
| `post-summarizer` | `rl/onprem/post-summarizer/llm-gateway-key` | $3, `30d` | 10 |
| `post-summarizer-staging` | `rl/onprem/post-summarizer-staging/llm-gateway-key` | $0.50, `30d` | 5 |
| metrics (decision 4 C only; none under the recommended A) | `rl/onprem/llm-gateway/metrics-key` | $0, `models: ["no-default-models"]` | none |

The `tpm_limit` values and the exact commands are written in the step, checked by the verifier, and replaced by step 2.6's results.

## Choices made in the draft

Each follows the spec, a vendor page or a precedent in this repo, and the step may change it:

- **Plain manifests rather than LiteLLM's Helm chart** (the spec leaves this to the build): the chart in LiteLLM's repository at `v1.115.1` is version 1.0.0, which is not among the versions published at `ghcr.io/berriai/litellm-helm` (read 2026-12-29), so it cannot be pinned as a released chart; and its default ServiceAccounts mount a token, which the spec turns off. Plain manifests carry every setting the spec asks for in a few files.
- **The model names `summarizer`, `summarizer-haiku` and `summarizer-nova`,** as the [step 3.2 spec](https://docs.russetleaf.dev/specs/phase-2/3.2-gateway-local-routing/)'s "Model groups" names them: `summarizer` is the group `prompts/summary-v1.yaml` in `russetleaf-llm-summarizer` asks for ([step 2.3 spec](https://docs.russetleaf.dev/specs/phase-2/2.3-summarizer-code/), build choice 2), Claude Haiku only until step 3.2 adds the local model and the fallback, and the other two are the [step 4.1 spec](https://docs.russetleaf.dev/specs/phase-2/4.1-evaluation-set/)'s evaluation command's; the [step 5.2b spec](https://docs.russetleaf.dev/specs/phase-2/5.2b-kagent-operations-assistant/) names the alias `claude-haiku`, which step 5.2b adds or corrects when it is built.
- **The Service name `litellm`,** as step 4.1's port-forward (`svc/litellm`) names it.
- **The resources:** a request of 250m CPU and 768Mi, limits of 1 CPU and 1536Mi, starting values until the step measures them.
- `app.kubernetes.io/part-of: llm-gateway`, the component's name, as Kyverno's `require-labels` asks; `hostUsers: false` is not set, since Kyverno's `pod-host-users` asks for it only in application namespaces.

## To check when the step is built

- That LiteLLM starts with a read-only root file system and only the listed `emptyDir` paths writable, including `prisma migrate deploy` on the first start; LiteLLM's production page also asks for `PRISMA_BINARY_CACHE_DIR` to be writable, while the image keeps the Prisma binaries at `/opt/prisma/binaries`, so the rehearsal in a local Talos-in-Docker cluster confirms which is needed.
- That `/health/readiness` answers without a key.
- The CloudNativePG operator's ports to the instance (the `llm-gateway-db` network policy admits 8000 and 5432 from `cnpg-system`).
- That the gateway verifies the database's certificate: the PostgreSQL arguments of Prisma take `sslmode` `prefer`, `disable` or `require` only, with `sslcert` and `sslaccept=strict` for the certificate check ([Prisma, PostgreSQL](https://www.prisma.io/docs/orm/v6/overview/databases/postgresql)), and do not say whether `strict` checks the host name. The rehearsal connects once with the real certificate, once with the instance given a certificate from another CA (refused expected), and once to a name outside the certificate's `dnsNames` (refused expected); if the host name is not checked, that goes to the operator as a departure from [ADR 1043](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/).
- That the CloudNativePG instance serves the internal CA's certificate (`openssl s_client -starttls postgres`) and reloads it after a renewal (the `cnpg.io/reload` label).
