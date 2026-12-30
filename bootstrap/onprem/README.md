# bootstrap/onprem: the folder the root application syncs

The root Application of the on-premises cluster `rl-onprem` syncs this folder ([Phase 1 step 3.1](https://docs.russetleaf.dev/specs/phase-1/3.1-gitops-argocd/)). At a fresh bootstrap, Talos applies the root Application, Cilium and Argo CD as inline manifests from `russetleaf-infra/envs/onprem` ([ADR 1039](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1039-bootstrap-through-talos-inline-manifests/)); Argo CD then adopts them from the files here, and they are handed over from Talos by Talos's documented procedure.

- `root.yaml`: the root Application, which manages this folder, itself included, in the `bootstrap` project.
- `projects.yaml`: the AppProjects `bootstrap`, `platform`, `apps` and `staging`, each limited to its repositories, namespaces and resource kinds, with warnings for orphaned resources.
- One file per component: an Application, in sync-wave order (the Gateway API and `prometheus-operator` CRDs first, then Cilium, then Argo CD, then the rest); Argo CD's values restore its health check for Applications, so a wave starts only when the Applications of earlier waves are healthy. A chart is a multi-source Application (the chart from its repository, written without `oci://` for an OCI registry, as `quay.io/jetstack/charts`; the values from `platform/<component>/overlays/onprem/values.yaml` in this repo); plain manifests are a Kustomize overlay (`platform/<component>/overlays/onprem/` or `apps/<component>/overlays/onprem/`), which may build on an upstream folder pinned to a release tag, as `platform/storage/` does, or on upstream files pinned the same way, as `platform/gateway-api/` does. Images in plain manifests are pinned by tag and digest in the `images:` list of their `kustomization.yaml`, which Renovate updates; a chart's version is its `targetRevision`, which Renovate's `argocd` manager updates, set in `renovate.json` to read the YAML files in this folder, where every Application is. Secrets created by hand until External Secrets has its AWS store (`argocd-notifications-secret`, `cloudflared-tunnel-token`, and in `monitoring` the Slack token and the heartbeat URL, with Grafana's admin until Dex) are not in Git, and the `platform` project's orphaned-resource warnings ignore them; so is External Secrets' own AWS key, the Secret `external-secrets-aws-key`, which the operator creates by hand and which stays until keyless access replaces it (step 9.1), as [External Secrets' README](../../platform/external-secrets/README.md) describes. The `ClusterSecretStore` that reads it is an Application of its own, `external-secrets-aws`, in wave 1, after every other Application, so that until the Secret exists only that Application is `Degraded` and nothing else waits for it. **An Application whose `ExternalSecret`s use `external-secrets-aws` goes in wave 2 or later,** so that it syncs only once the store is healthy: `mariadb` (wave 2), whose backup key comes from Secrets Manager, then `valkey` (wave 3) and `secret-rotation` (wave 4), which run in the namespace `wordpress` that `mariadb` creates (step 4.5, [`platform/mariadb/README.md`](../../platform/mariadb/README.md)); `logging` and `logging-host` (wave 2, step 4.6) and `tracing` (wave 2, step 7.4) do too; cloudflared and monitoring still read Secrets made by hand. MariaDB Operator's CRDs are an Application of their own, `mariadb-operator-crds` (wave -6), never pruned and without the resources finalizer, since deleting a CRD deletes the database; the operator is `mariadb-operator` (wave 0).

Cilium syncs only by hand, since a broken networking change would stop Argo CD from syncing its revert. `tracing` also syncs only by hand until step 7.4's decisions 1, 4, 5 and 6 are answered, since it is built on pending options and the root Application would otherwise deploy it as soon as it reaches `main`. Everything else syncs automatically. The Cilium and Argo CD values files are also what `envs/onprem` renders for a fresh bootstrap, so the two never differ.

## The monitoring secrets made by hand

Alertmanager and Grafana read three Secrets in `monitoring` that are not in Git until External Secrets has its AWS store (step 4.2's AWS half; Grafana's until Dex, step 4.7). Create them before the `monitoring` Application's first sync, from the operator's terminal with the WireGuard tunnel up and the operator's kubeconfig, each value piped from Bitwarden so it never reaches a command line, a file or the screen. The Bitwarden items come from the Slack and monitoring setup guide (the bot token, Part 2; the heartbeat URL, Part 6) and the step 4.4 spec (Grafana's admin password, 24 characters as an account password).

The Bitwarden CLI must already be signed in (`bw login`). First check whether it is unlocked in this terminal:

```bash
export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
[ "$(bw status | jq -r .status)" = unlocked ] && echo "Bitwarden unlocked" || echo "Bitwarden LOCKED"
```

Unlock it only if it prints `Bitwarden LOCKED`, in a block of its own, since `bw unlock` asks for `Master password`: the Bitwarden master password of the project's account, typed from memory. The session key goes straight into `BW_SESSION`, never to the screen:

```bash
export BW_SESSION="$(bw unlock --raw)"
```

Then:

```bash
bw sync
kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply --server-side -f -
v="$(bw get password 'Slack russetleaf - bot token')" && [ -n "${v}" ] \
  && printf '%s' "${v}" | kubectl -n monitoring create secret generic monitoring-slack-token --from-file=token=/dev/stdin \
  && echo "Slack token saved" || echo "Slack token not saved"
v="$(bw get password 'Healthchecks.io russetleaf - rl-onprem alertmanager ping URL')" && [ -n "${v}" ] \
  && printf '%s' "${v}" | kubectl -n monitoring create secret generic monitoring-heartbeat-url --from-file=url=/dev/stdin \
  && echo "Heartbeat URL saved" || echo "Heartbeat URL not saved"
v="$(bw get password 'rl-onprem - Grafana admin login')" && [ -n "${v}" ] \
  && printf '%s' "${v}" | kubectl -n monitoring create secret generic monitoring-grafana-admin \
       --from-literal=admin-user=admin --from-file=admin-password=/dev/stdin \
  && echo "Grafana admin saved" || echo "Grafana admin not saved"
unset v
kubectl -n monitoring get secrets monitoring-slack-token monitoring-heartbeat-url monitoring-grafana-admin
bw lock
```

Expected: `Syncing complete.`; `namespace/monitoring serverside-applied`; `secret/monitoring-slack-token created` with `Slack token saved`, and the same pair for the heartbeat URL and Grafana's admin; the three Secrets listed as `Opaque` with `DATA` 1, 1 and 2; and `Your vault is locked.` The namespace is applied server-side because Argo CD adopts it at the Application's first sync, and its `managedNamespaceMetadata` can manage labels on an adopted namespace only if it was not applied client-side. After that sync, `kubectl get namespace monitoring --show-labels` includes `pod-security.kubernetes.io/enforce=restricted`. A leaked value is replaced as the credential leak runbook describes (`https://docs.russetleaf.dev/runbooks/credential-leak/`).

## Grafana's Loki password on a fresh build

Grafana's main organization reads Loki through the gateway as the user `apps` (step 6.3, decision 7B), with the password from the Secret `logging-grafana-loki-gateway`, which an `ExternalSecret` in `monitoring` fills. Grafana reads it through `envValueFrom` only when it starts, and the variable is optional, so on a fresh build Grafana (an earlier wave) starts before the Secret exists and its data source has an empty password until it is restarted. Once the `logging` Application is `Healthy`, from the operator's terminal with the WireGuard tunnel up and the operator's kubeconfig:

```bash
kubectl -n monitoring get secret logging-grafana-loki-gateway
kubectl -n monitoring rollout restart deployment/monitoring-grafana
kubectl -n monitoring rollout status deployment/monitoring-grafana --timeout=180s
```

Expected: the Secret listed as `Opaque` with `DATA` 1; `deployment.apps/monitoring-grafana restarted`; `deployment "monitoring-grafana" successfully rolled out`. Then, in Grafana's main organization, **Explore** with the data source **Loki** shows application logs. If the Secret is not found, the `ExternalSecret` has not synced: check `kubectl -n monitoring get externalsecret logging-grafana-loki-gateway` for `SecretSynced` first. The organization **Security** and its data source need no step: the CronJob `monitoring-grafana-security-org` recreates both within 5 minutes of Grafana's restart, with the `security` password from the Secret `monitoring-grafana-security-org-loki` (PENDING the operator: P1 6.3 spec, pending decisions (docs PR on `agent/p1-6.3-loki-gateway-docs`), since that Secret needs the key `security` in the Secrets Manager entry `rl/onprem/monitoring/loki-gateway-credentials`).
