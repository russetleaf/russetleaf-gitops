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
2. **Wave 0:** the Deployment, the Service, the CronJob, the PodDisruptionBudget, the ServiceMonitor, and the Job `wordpress-install`, an Argo CD `Sync` hook. On an empty database the Job runs `wp core install --quiet --skip-email`, so the generated administrator password is printed nowhere; on an installed site it skips the install. On every sync it then sets the permalink structure `/%postname%/` with `wp rewrite structure`, only when it differs (step 8.9's posts are at `https://russetleaf.dev/<slug>/`). The pods' readiness check, `/readyz`, fails until WordPress is installed, so the Deployment is healthy only once the Job has installed the site.
3. **Wave 1:** the HTTPRoute `wordpress` for russetleaf.dev and www.russetleaf.dev, created only once wave 0 is healthy and the Job has completed. A failed install stops the sync before the route exists, and the image refuses `/wp-admin/install.php` (`403`) in any case.

## Taking over russetleaf.dev from `smoke`

The test Application `smoke` (step 4.3, `bootstrap/onprem/smoke.yaml`) stays in this change: its HTTPRoute `smoke-test/smoke` serves the same hostnames on the same Gateway, with the same match (none given, so every path). The Gateway API's precedence rules (`HTTPRouteRule.Matches` in `apis/v1/httproute_types.go`) settle such a tie across Routes by "The oldest Route based on creation timestamp", then "The Route appearing first in alphabetical order by `{namespace}/{name}`", so `smoke`, created first, keeps answering russetleaf.dev while both exist, and WordPress is checked through its Service from inside the cluster until then. A follow-up pull request removes `smoke`, its namespace `smoke-test` and the `apps` project's destination for it once WordPress passes its checks; `wordpress` is then the only Route for the hostnames. Rolling that back restores `smoke` from Git, but `wordpress`, then the older Route, keeps the hostnames until its own route is removed or WordPress's Application is rolled back too. That Cilium applies the timestamp rule is checked on the first sync.

## Before the first sync

- The Secrets Manager entries `rl/onprem/wordpress/media-access-key` and `rl/onprem/wordpress/ses-smtp`, from `russetleaf-infra/envs/onprem` (step 5.2's OpenTofu part).
- The chart's digest in `bootstrap/onprem/wordpress.yaml` (`targetRevision`) and the image's in `overlays/onprem/values.yaml` (`image.digest`), from the first release's notes in `russetleaf-wordpress`; both are placeholders of zeros until then, and the first promotion pull request ([below](#promotion)) sets them. The `apache_exporter` image is already pinned: `v1.1.3` at its multi-architecture index digest, read from `quay.io` on 2026-12-28.
- The Google group `russetleaf-wordpress-admin@russetleaf.dev`, which receives WordPress's notices to its administrator.

## Promotion

Each release of `russetleaf-wordpress` opens a pull request here (Phase 1 [step 5.3](https://docs.russetleaf.dev/specs/phase-1/5.3-image-promotion/)), titled `Promote russetleaf-wordpress <version>`, from a branch `promote/wordpress-<version>`. The GitHub App `russetleaf-promotion` opens it, and it changes two lines: the image's digest (`image.digest` in `overlays/onprem/values.yaml`) and the chart's digest (`targetRevision` of the chart's source in `bootstrap/onprem/wordpress.yaml`). Its body is a normal change's **Change** section, with the release notes, both digests and their transparency-log entries. The operator merges it once the required checks pass, and Argo CD's `on-sync-succeeded` notification reports the sync in `#rl-deploys`; a bad release is undone by reverting the merge.

The required check `promotion-paths` (`.github/workflows/promotion-paths.yml`, its rules in `tools/promotion_paths.py`) fails a pull request opened by the App that changes anything but those two digests, any pull request with a commit GitHub has not verified, any pull request with a commit by the App that the App did not open, and any pull request whose base is not `main`; it runs again when a pull request's base is changed. It does not stop a verified commit by another account pushed onto someone else's pull request, nor the App merging any pull request whose required checks pass: what a leaked promotion key may do is pending the operator's decision (step 5.3's spec). Renovate does not update the image or the chart (`renovate.json`).

## Rotation

The rotation job ([`platform/secret-rotation/README.md`](../../platform/secret-rotation/README.md)) restarts the Deployment `wordpress` after each change of the database user or Valkey's passwords, and regenerates `wordpress-salts` through its force-sync annotation, which signs everyone out. The Application ignores the restart annotation and the force-sync annotation, so a sync never undoes a rotation.

## Decisions still open

These are built as recommended and marked `PENDING` in the files, until the operator answers them in the spec:

- **The administrator's user name** `rl-admin`, from the proposed naming rule for WordPress users (`rl-<role>`).
- **Decision 4A, user namespaces:** `hostUsers` is left out until a test pod runs with user namespaces on the nodes; then the overlay sets it to `false`.

Decision 8, personal-data exports, is answered (option A, 2026-12-29): the image's must-use plugin `privacy-exports` always writes the exports to the media bucket's root, `wp-personal-data-exports/`, outside `uploads/*`, and the `privacyExports` value is removed from the chart by decision 8A, so the overlay sets none. This depends on `russetleaf-wordpress` pull request [#40](https://github.com/russetleaf/russetleaf-wordpress/pull/40) (`agent/5.2-wordpress-deploy-fix`) merging first: until it does, the chart on the `russetleaf-wordpress` prep branches still requires `privacyExports.location`.

## References

- [Phase 1 step 5.2 spec](https://docs.russetleaf.dev/specs/phase-1/5.2-wordpress-deployment/)
- [ADR 1047, in-cluster credentials and rotation](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)
- Argo CD: [sync phases and waves](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/)
