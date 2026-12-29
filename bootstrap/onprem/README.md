# bootstrap/onprem: the folder the root application syncs

The root Application of the on-premises cluster `rl-onprem` syncs this folder ([Phase 1 step 3.1](https://docs.russetleaf.dev/specs/phase-1/3.1-gitops-argocd/)). At a fresh bootstrap, Talos applies the root Application, Cilium and Argo CD as inline manifests from `russetleaf-infra/envs/onprem` ([ADR 1039](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1039-bootstrap-through-talos-inline-manifests/)); Argo CD then adopts them from the files here, and they are handed over from Talos by Talos's documented procedure.

- `root.yaml`: the root Application, which manages this folder, itself included, in the `bootstrap` project.
- `projects.yaml`: the AppProjects `bootstrap`, `platform`, `apps` and `staging`, each limited to its repositories, namespaces and resource kinds, with warnings for orphaned resources.
- One file per component: an Application, in sync-wave order (the Gateway API and `prometheus-operator` CRDs first, then Cilium, then Argo CD, then the rest); Argo CD's values restore its health check for Applications, so a wave starts only when the Applications of earlier waves are healthy. A chart is a multi-source Application (the chart from its repository, written without `oci://` for an OCI registry, as `quay.io/jetstack/charts`; the values from `platform/<component>/overlays/onprem/values.yaml` in this repo); plain manifests are a Kustomize overlay (`platform/<component>/overlays/onprem/` or `apps/<component>/overlays/onprem/`), which may build on an upstream folder pinned to a release tag, as `platform/storage/` does, or on upstream files pinned the same way, as `platform/gateway-api/` does. Images in plain manifests are pinned by tag and digest in the `images:` list of their `kustomization.yaml`, which Renovate updates; a chart's version is its `targetRevision`, which Renovate's `argocd` manager updates, set in `renovate.json` to read the YAML files in this folder, where every Application is. No Secret is in Git. The one Secret created by hand is External Secrets' own AWS key, the Secret `external-secrets-aws-key`, which stays until keyless access replaces it (step 9.1), as [External Secrets' README](../../platform/external-secrets/README.md) describes; the `platform` project's orphaned-resource warnings ignore it. Every other Secret is an `ExternalSecret`'s, owned by it, so Argo CD does not count it as orphaned. The `ClusterSecretStore` that reads it is an Application of its own, `external-secrets-aws`, in wave 1, after every Application that needs no Secret from Secrets Manager. Until the Secret exists, that Application is `Degraded` and every Application in wave 2 or later waits for it: on a fresh bootstrap the site's tunnel (`cloudflared`), monitoring and alerting (`monitoring`), Argo CD's notifications (`argocd-secrets`) and the database and cache do not start until the operator has created `external-secrets-aws-key`, so that Secret is created as soon as External Secrets is running. **An Application whose `ExternalSecret`s use `external-secrets-aws` goes in wave 2 or later,** so that it syncs only once the store is healthy: in wave 2, `mariadb`, whose backup key comes from Secrets Manager, `cloudflared` (the tunnel token), `monitoring` (Alertmanager's Slack token and heartbeat URL, and Grafana's admin account) and `argocd-secrets` (Argo CD Notifications' bot token, apart from Argo CD's own Application in wave -4); then `valkey` (wave 3) and `secret-rotation` (wave 4), which run in the namespace `wordpress` that `mariadb` creates (step 4.5, [`platform/mariadb/README.md`](../../platform/mariadb/README.md)). Each namespace whose `ExternalSecret`s use the store carries the label `russetleaf.dev/external-secrets: "true"`: in its `Namespace` manifest, or through its Application's `managedNamespaceMetadata` (`monitoring`, and `argocd-secrets` for Talos's namespace `argocd`). MariaDB Operator's CRDs are an Application of their own, `mariadb-operator-crds` (wave -6), never pruned and without the resources finalizer, since deleting a CRD deletes the database; the operator is `mariadb-operator` (wave 0).

Cilium syncs only by hand, since a broken networking change would stop Argo CD from syncing its revert; everything else syncs automatically. The Cilium and Argo CD values files are also what `envs/onprem` renders for a fresh bootstrap, so the two never differ.

## The secrets from Secrets Manager

The Secrets that cloudflared, Alertmanager, Grafana and Argo CD Notifications read are not made by hand: each is written by its `ExternalSecret` from an entry in Secrets Manager in russetleaf-onprem (improvement I1-106), and refreshed hourly.

| Secret | Namespace | Secrets Manager entry | Who writes the entry |
|---|---|---|---|
| `argocd-notifications-secret` (key `slack-token`) | `argocd` | `rl/onprem/argocd/slack-bot-token` | The operator, from Bitwarden |
| `cloudflared-tunnel-token` (key `token`) | `cloudflared` | `rl/onprem/cloudflared/tunnel-token` | OpenTofu, from the tunnel |
| `monitoring-grafana-admin` (keys `admin-user`, `admin-password`) | `monitoring` | `rl/onprem/monitoring/grafana-admin` (JSON, the same two fields) | The operator, from Bitwarden |
| `monitoring-heartbeat-url` (key `url`) | `monitoring` | `rl/onprem/monitoring/heartbeat-url` | The operator, from Bitwarden |
| `monitoring-slack-token` (key `token`) | `monitoring` | `rl/onprem/monitoring/slack-bot-token` | The operator, from Bitwarden |

The entries the operator writes are set from Bitwarden after `envs/onprem` creates them, as `russetleaf-infra`'s [`envs/onprem/README.md`](https://github.com/russetleaf/russetleaf-infra/blob/main/envs/onprem/README.md) describes ("The values set by hand in Secrets Manager"), with each value piped so it never reaches a command line, a file or the screen. They must hold their values before the Applications in wave 2 first sync; an empty entry leaves its `ExternalSecret` `SecretSyncedError` and the component without its Secret.

After the sync, with the WireGuard tunnel up and the operator's kubeconfig:

```bash
kubectl -n argocd get externalsecret argocd-notifications-secret
kubectl -n cloudflared get externalsecret cloudflared-tunnel-token
kubectl -n monitoring get externalsecrets
kubectl get namespace argocd cloudflared monitoring -L russetleaf.dev/external-secrets
```

Expected: each of the five `ExternalSecret`s `STATUS` `SecretSynced` and `READY` `True`, and the three namespaces with `true` in the label's column. A value is changed in Secrets Manager, never in the cluster: a Secret edited by hand is overwritten with the entry's value at the next refresh, within an hour. A leaked value is replaced as the credential leak runbook describes (`https://docs.russetleaf.dev/runbooks/credential-leak/`).
