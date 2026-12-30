# `platform/mlflow`: experiment tracking and model registry

The MLflow tracking server and model registry ([Phase 2 step 4.4](https://docs.russetleaf.dev/specs/phase-2/4.4-mlflow/); [ADR 2001](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2001-mlops-lifecycle/)): every evaluation run is an MLflow run, and the registered models `rl-summarizer-config` and `rl-local-summarizer` carry `champion` aliases. Metadata lives in a MariaDB of its own with TLS required, backed up every 6 hours, and artifacts in an S3 bucket the server serves, since the registry cannot be rebuilt.

## Draft status

This folder is a draft built ahead of the step. **No Application syncs it:** the Application `mlflow` is kept as `application.yaml` in this folder, where neither the root Application (which syncs `bootstrap/onprem/` only) nor any other reads it, and `base/kustomization.yaml` does not list it; `tools/render_manifests.py`, which renders only the Applications in `bootstrap/onprem/`, does not include it.

### To sync

The step moves `application.yaml` to `bootstrap/onprem/mlflow.yaml` and adds the AppProject `platform`'s destination for `mlflow` once these are done:

- the operator answers the spec's decisions 1, 2 and 3 (below);
- `russetleaf-infra` builds `modules/s3-mlops` and the bucket `rl-onprem-mlflow-artifacts-<suffix>` in `envs/onprem`, whose name replaces the placeholder in `base/deployment.yaml` and `base/networkpolicy.yaml`, with MLflow's scoped key at `rl/onprem/mlflow/s3`, the backup key for the backup bucket's `mlflow/` prefix at `rl/onprem/mlflow/db-backup-access-key` (the same kind of key as WordPress's), and the Cloudflare Access application for the UI's hostname;
- under decision 1 A, the operator writes the admin password from the Bitwarden item `MLflow rl-onprem - admin login` to `rl/onprem/mlflow/admin` from their own terminal, and the build runs the auth app's migrations against a scratch MariaDB (below);
- the Kyverno policy `restrict-image-registries` (Phase 1 step 6.1) lists `ghcr.io/mlflow/mlflow`, which its allowed list does not yet hold;
- the [MariaDBBackupTooOld runbook](../../docs/runbooks/MariaDBBackupTooOld.md) and the disaster recovery plan's MariaDB restore name MLflow's database too.

Until then, the folder is checked by rendering it directly:

```bash
mkdir -p /tmp/mlflow
kustomize build platform/mlflow/overlays/onprem > /tmp/mlflow/mlflow.yaml
kubeconform -strict -summary -skip CustomResourceDefinition -kubernetes-version 1.36.8 \
  -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/c8d113b36f975e6aa942b34a80a2074d242dea08/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  /tmp/mlflow
checkov -d /tmp/mlflow --framework kubernetes --compact
```

kubeconform finds 24 resources valid. Checkov reports two findings:

- `CKV2_K8S_6` (no Kubernetes `NetworkPolicy`): the pod has the `CiliumNetworkPolicy` `mlflow-server`, which Checkov does not read; the same finding is in `.checkov-manifests.baseline` for the platform's other Cilium-only components.
- `CKV_K8S_35` (Secrets as environment variables): MLflow reads the backend store URI, the admin's first password and the Flask secret key from its environment; the bucket's key, which boto3 reads from a file, and the auth configuration are mounted as files. **The controls that limit this deviation are PENDING the operator:** the step 4.4 spec gives none, so the entry is not accepted before the operator decides it, with the requirement, its scope and its limiting controls stated as `AGENTS.md`'s rule "Accepted deviations are recorded as controlled" asks.

Both go into the baseline when the Application moves to `bootstrap/onprem/`. The alert's unit tests pass (`mise exec aqua:prometheus/prometheus@3.17.0 -- python3 tools/test_alert_rules.py platform/mlflow/base/rules`); CI runs them already, since the tool reads every `platform/*/base/rules` folder.

## What is here

- `base/namespace.yaml`: the namespace `mlflow` at the `restricted` Pod Security level, with `env: prod`, External Secrets, the internal CA's bundle and the Gateway's route label, never pruned.
- `base/mariadb.yaml`: the `MariaDB` `mlflow` (one member, 11.4 LTS, TLS from the internal CA required by the server, the claim kept), the database and user `mlflow` (`REQUIRE SSL`) with grants on that database only, and, under decision 1 A, the database and user `mlflow_auth` for the auth app's user store.
- `base/externalsecrets.yaml`: the generated database passwords (External Secrets' `Password` generator, as WordPress's), the backend store URI over TLS checked against the internal CA, the artifact bucket's key (mounted as a shared credentials file), the backup key, and, under decision 1 A, the auth configuration (`default_permission = NO_PERMISSIONS`), the admin's first password and the Flask secret key.
- `base/backup.yaml`: the `Backup` `mlflow-6h`, every 6 hours, of `mlflow` and `mlflow_auth` to the backup bucket's `mlflow/` prefix.
- `base/rules/mlflow.yaml`: WordPress's backup-age alert, `MariaDBBackupTooOld`, for the CronJob `mlflow-6h`, with its unit tests.
- `base/deployment.yaml`: `mlflow-server`, one replica on `rl-onprem-cp03` by node affinity, `--serve-artifacts` with `--artifacts-destination`, `--allowed-hosts` limited to the Service name and the public hostname, `--app-name basic-auth` under decision 1 A; UID 65532, a read-only root file system with `/tmp` as an `emptyDir`, no capabilities, the runtime's seccomp profile and no service-account token; probes on `/health`, which the auth app leaves open.
- `base/service.yaml`: `mlflow-server`, port 5000 (MariaDB Operator names the database's Service `mlflow`).
- `base/route.yaml`: the UI's `HTTPRoute` on the public Gateway, behind Cloudflare Access.
- `base/networkpolicy.yaml`: `mlflow-server` (in: the Gateway and `actions-runner-controller-runners` on 5000; out: DNS, its MariaDB and the bucket), `mlflow-db` and `mlflow-db-backup`.
- The image, `ghcr.io/mlflow/mlflow` `v3.19.0-full`, pinned by tag and digest in `base/kustomization.yaml`; `renovate.json` limits it to `v<x>.<y>.<z>-full` tags.

## Pending decisions

Each is marked `PENDING` in the manifests, with values set to the spec's recommended option:

- **Decision 1, how callers inside the cluster authenticate:** option A, MLflow's basic authentication. The draft builds the server side only: the auth app, its user store in the same MariaDB (`mlflow_auth`), the default permission `NO_PERMISSIONS`, the admin's first password from the `ExternalSecret` `mlflow-admin` as `MLFLOW_AUTH_ADMIN_PASSWORD`, and the Flask secret key MLflow's auth app needs. The callers' users (`evaluation`, later `online-evaluation` and `fine-tuning`), their permissions and their secrets at `rl/onprem/<namespace>/mlflow` are not built: they are created through MLflow's API once the server runs. Before the first sync, the build runs the auth app's migrations (`python -m mlflow.server.auth db upgrade --url <database_url>`) against a scratch MariaDB, since MLflow documents only SQLite and PostgreSQL for the store; if they fail, the store moves to SQLite on a volume backed up with the server. After the first start, a second pull request removes `mlflow-admin` and `MLFLOW_AUTH_ADMIN_PASSWORD`, and the Secrets Manager entry is deleted. Under option B, the auth app, its configuration, its Secrets and the `mlflow_auth` objects are removed.
- **Decision 2, the UI's public hostname** ([spec, decision 2](https://github.com/russetleaf/russetleaf-docs/blob/main/docs/specs/phase-2/4.4-mlflow.md#decisions), added in [russetleaf-docs pull request #729](https://github.com/russetleaf/russetleaf-docs/pull/729)): a name published in the public zone, and one the naming standard does not cover. The draft uses option A, `experiments.russetleaf.dev`, by the standard's rule that public hostnames name the service, not the software, with `experiments` (MLflow) proposed for the standard's admin hostnames row. Option B is `models.russetleaf.dev`; under option C (no public hostname), `base/route.yaml` and the public name in `--allowed-hosts` are removed, and the Access application is not created. The hostname is in `base/route.yaml` and in `--allowed-hosts` in `base/deployment.yaml`.
- **Decision 3, the database backup credential** ([spec, decision 3](https://github.com/russetleaf/russetleaf-docs/blob/main/docs/specs/phase-2/4.4-mlflow.md#decisions)): a new credential, `rl/onprem/mlflow/db-backup-access-key`. The draft uses option A, a key of MLflow's own limited to the backup bucket's `mlflow/` prefix, write and list only, since Kyverno's `externalsecret-key-prefix` lets this namespace read only `rl/onprem/mlflow/`, so WordPress's backup key cannot be shared without an exception (option C). The brief also covers the network policies' path-style name `s3.us-east-1.amazonaws.com`, which admits a request to any bucket behind the endpoint; it stays until the build tests each client's addressing style (option A), or is replaced at once by the buckets' virtual-hosted names (option B). Marked in `base/externalsecrets.yaml`, `base/networkpolicy.yaml` and `base/backup.yaml`.

## Choices made in the draft

Each follows the spec, a vendor page or a precedent in this repo, and the step may change it:

- **The `-full` image:** MLflow's image README says the default image "contains only the core MLflow package without extra dependencies", while `-full` has the MySQL driver and S3 support the server needs.
- **The Service and Deployment `mlflow-server`,** since MariaDB Operator names the database's Service `mlflow`, after the resource the spec names.
- **The alert under WordPress's name, `MariaDBBackupTooOld`,** with its runbook, as the spec's "the backup-age alert of WordPress's backup reused for it".
- **No metrics exporter and no ServiceMonitor:** the backup-age alert reads kube-state-metrics, and `rl-onprem-cp03`'s memory budget is tight; the network policy does not admit Prometheus, since nothing scrapes the server, and the rule is added with the metrics if they are turned on.
- **The resources:** starting values (the server 100m CPU and 512Mi requested, 1 CPU and 1Gi limits; MariaDB 256Mi requested, 512Mi limit) until the step measures them.
- `app.kubernetes.io/part-of: mlflow`, as Kyverno's `require-labels` asks.

## Not in this repository

The spec's other work is outside `russetleaf-gitops`: the bucket, its replication and the scoped credential (`russetleaf-infra`); the gate's MLflow logging (the workflow step 4.3 builds); the registered models, aliases and the mirror bucket's feed (made through MLflow's API once the server runs); and the governance and disaster recovery updates (`russetleaf-docs`).

## To check when the step is built

- That MLflow starts as UID 65532 with a read-only root file system and only `/tmp` writable.
- That the `--allowed-hosts` list admits the probes' Host header, the in-cluster callers and the public hostname, and nothing else.
- That PyMySQL accepts `ssl_ca` and `ssl_check_hostname` in the URI and verifies MariaDB's certificate against the internal CA.
