# WordPress on rl-onprem

russetleaf.dev, deployed by the Application `wordpress` ([`bootstrap/onprem/wordpress.yaml`](../../bootstrap/onprem/wordpress.yaml)) from the `russetleaf-wordpress` chart, which the [`russetleaf-wordpress`](https://github.com/russetleaf/russetleaf-wordpress) repo builds and publishes with its image (at `oci://ghcr.io/russetleaf/charts/russetleaf-wordpress`). Built in Phase 1 [step 5.2](https://docs.russetleaf.dev/specs/phase-1/5.2-wordpress-deployment/).

## What is here

| Path | What it holds |
| --- | --- |
| `overlays/onprem/values.yaml` | The chart's values on rl-onprem, and nothing else: the site's hostnames, the media bucket and hostname, the SMTP endpoint, two replicas over the node roles, Apache's workers, the image's digest |
| `base/externalsecrets.yaml` | The Secrets the chart mounts that no other Application makes: `wordpress-salts` (generated in the cluster), `wordpress-media-access-key` and `wordpress-ses-smtp` (from Secrets Manager) |
| `base/rules/` | The alerts `WordPressCronBacklog`, `WordPressObjectCacheHitRatioLow` and `WordPressApacheWorkersSaturated`, with their `promtool` tests |

The chart makes the rest: the Deployment `wordpress` with the `apache_exporter` sidecar, the Service, the PodDisruptionBudget, the CronJob `wordpress-cron`, the first-run Job `wordpress-install`, the HTTPRoute, the CiliumNetworkPolicy and the ServiceMonitor. The Secrets `wordpress-db-active` and `valkey-users` come from step 4.5's Applications `secret-rotation` and `valkey`, the namespace and its labels from `mariadb`. The log alert `WordPressPHPFatalErrors` is a Loki rule, in `platform/logging/base/rules/wordpress.yaml`.

## Sync order

On every sync, Argo CD applies the Application in this order:

1. **Wave -1:** the ExternalSecrets, the ServiceAccount and the network policy. Argo CD counts an ExternalSecret healthy only once its `Ready` condition is `True`, so the next wave starts once the Secrets exist.
2. **Wave 0:** the Deployment, the Service, the CronJob, the PodDisruptionBudget, the ServiceMonitor, and the Job `wordpress-install`, an Argo CD `Sync` hook. On an empty database the Job runs `wp core install --quiet --skip-email`, so the generated administrator password is printed nowhere; on an installed site it does nothing. The pods' readiness check, `/readyz`, fails until WordPress is installed, so the Deployment is healthy only once the Job has installed the site.
3. **Wave 1:** the HTTPRoute `wordpress` for russetleaf.dev and www.russetleaf.dev, created only once wave 0 is healthy and the Job has completed. A failed install stops the sync before the route exists, and the image refuses `/wp-admin/install.php` (`403`) in any case.

## Before the first sync

- The Secrets Manager entries `rl/onprem/wordpress/media-access-key` and `rl/onprem/wordpress/ses-smtp`, from `russetleaf-infra/envs/onprem` (step 5.2's OpenTofu part).
- The chart's digest in `bootstrap/onprem/wordpress.yaml` (`targetRevision`) and the image's in `overlays/onprem/values.yaml` (`image.digest`), from the first release's notes in `russetleaf-wordpress`; both are placeholders of zeros until then. The `apache_exporter` image's digest (`exporter.image.digest`) is read from the registry and set at the same time.
- The Google group `russetleaf-wordpress-admin@russetleaf.dev`, which receives WordPress's notices to its administrator.

## Rotation

The rotation job ([`platform/secret-rotation/README.md`](../../platform/secret-rotation/README.md)) restarts the Deployment `wordpress` after each change of the database user or Valkey's passwords, and regenerates `wordpress-salts` through its force-sync annotation, which signs everyone out. The Application ignores the restart annotation and the force-sync annotation, so a sync never undoes a rotation.

## Decisions still open

These are built as recommended and marked `PENDING` in the files, until the operator answers them in the spec:

- **Decision 8, personal-data exports:** `privacyExports.location: bucket-root` (option A), which the image's must-use plugin `privacy-exports` reads; `uploads` keeps WordPress's own folder.
- **The administrator's user name** `rl-admin`, from the proposed naming rule for WordPress users (`rl-<role>`).
- **Decision 4A, user namespaces:** `hostUsers` is left out until a test pod runs with user namespaces on the nodes; then the overlay sets it to `false`.

## References

- [Phase 1 step 5.2 spec](https://docs.russetleaf.dev/specs/phase-1/5.2-wordpress-deployment/)
- [ADR 1047, in-cluster credentials and rotation](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)
- Argo CD: [sync phases and waves](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/)
