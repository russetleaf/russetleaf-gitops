# WordPress on rl-onprem

russetleaf.dev, deployed by the Application `wordpress` ([`bootstrap/onprem/wordpress.yaml`](../../bootstrap/onprem/wordpress.yaml)) from the `russetleaf-wordpress` chart, which the [`russetleaf-wordpress`](https://github.com/russetleaf/russetleaf-wordpress) repo builds and publishes with its image (at `oci://ghcr.io/russetleaf/charts/russetleaf-wordpress`). Built in Phase 1 [step 5.2](https://docs.russetleaf.dev/specs/phase-1/5.2-wordpress-deployment/).

## What is here

| Path | What it holds |
| --- | --- |
| `overlays/onprem/values.yaml` | The chart's values on rl-onprem, and nothing else: the site's hostnames, the media bucket and hostname, the SMTP endpoint, two replicas over the node roles, Apache's workers, the image's digest |
| `base/externalsecrets.yaml` | The Secrets the chart mounts that no other Application makes: `wordpress-salts` (generated in the cluster), `wordpress-media-access-key` and `wordpress-ses-smtp` (from Secrets Manager) |
| `base/rules/` | The alerts `WordPressCronBacklog`, `WordPressObjectCacheHitRatioLow` and `WordPressApacheWorkersSaturated`, with their `promtool` tests |
| `base/backup-presync.yaml` | The `Backup` `wordpress-presync`, the database backup taken before every sync (step 5.7) |

The chart makes the rest: the Deployment `wordpress` with the `apache_exporter` sidecar, the Service, the PodDisruptionBudget, the CronJob `wordpress-cron`, the first-run Job `wordpress-install`, the HTTPRoute, the CiliumNetworkPolicy and the ServiceMonitor. The Secrets `wordpress-db-active` and `valkey-users` come from step 4.5's Applications `secret-rotation` and `valkey`, the namespace and its labels from `mariadb`. The log alert `WordPressPHPFatalErrors` is a Loki rule, in `platform/logging/base/rules/wordpress.yaml`.

## Sync order

On every sync, Argo CD applies the Application in this order:

1. **PreSync:** the `Backup` `wordpress-presync`, a one-off dump of the `wordpress` database to the backup bucket, beside `wordpress-6h`'s dumps (step 5.7, decision 1A). Argo CD's custom health check for MariaDB Operator's `Backup` (in `platform/argocd/overlays/onprem/values.yaml`) reports it healthy only once its `Complete` condition has the reason `JobComplete`, so nothing below is applied until the dump is written, and a failed backup fails the sync with the running version left in place. It runs on every sync, a promotion, a change of values or a self-heal, and is replaced on the next one (`BeforeHookCreation`); its dumps expire with the bucket's 30-day lifecycle rule.
2. **Wave -1:** the ExternalSecrets, the ServiceAccount and the network policy. Argo CD counts an ExternalSecret healthy only once its `Ready` condition is `True`, so the next wave starts once the Secrets exist.
3. **Wave 0:** the Deployment, the Service, the CronJob, the PodDisruptionBudget, the ServiceMonitor, and the Job `wordpress-install`, an Argo CD `Sync` hook. On an empty database the Job runs `wp core install --quiet --skip-email`, so the generated administrator password is printed nowhere; on an installed site it skips the install. On every sync it then sets the permalink structure `/%postname%/` with `wp rewrite structure`, only when it differs (step 8.9's posts are at `https://russetleaf.dev/<slug>/`). The pods' readiness check, `/readyz`, fails until WordPress is installed, so the Deployment is healthy only once the Job has installed the site.
4. **Wave 1:** the HTTPRoute `wordpress` for russetleaf.dev and www.russetleaf.dev, created only once wave 0 is healthy and the Job has completed. A failed install stops the sync before the route exists, and the image refuses `/wp-admin/install.php` (`403`) in any case.
5. **PostSync:** the Job `wordpress-update-db` (the chart's, step 5.7), once every resource is synced and healthy: when `wp core update-db --dry-run` reports a database upgrade to do, which happens only after a release that changes `$wp_db_version`, it runs `wp core update-db`, so the schema follows the code without anyone opening the admin screens; otherwise it changes nothing.

A restore of the database is made with the Application's automatic sync turned off first (the rollback runbooks), since a sync during the restore would take a `wordpress-presync` dump of the state being replaced, and that dump would then be the newest in the bucket.

## Promotion

The image and the chart move only by pull request, and only with their digests: `image.digest` in `overlays/onprem/values.yaml` and `targetRevision` in `bootstrap/onprem/wordpress.yaml` (step 5.7):

1. A release of `russetleaf-wordpress` opens a pull request moving staging's references, which merges by itself once the required checks pass (step 5.3's bump job, pointed at staging).
2. That merge starts [`staging-promotion`](../../.github/workflows/staging-promotion.yml), which runs `staging-test` in the private repository `russetleaf-onprem-jobs` and follows it to its end.
3. On a pass, its job `promote-to-prod` opens the pull request `Promote russetleaf-wordpress <version> to production` on the branch `promote/wordpress-<version>`, with the staging results and the **Change** section, labeled `schema-change` when `$wp_db_version` differs from production's image. The operator merges it: the first three promotions and every `schema-change` one stay normal changes (decision 2A), a `schema-change` one in a maintenance window.
4. On a failure, nothing is promoted: `#rl-onprem-staging` shows the failing stage, and `#rl-deploys` the failed run.

The pipeline needs two parts other steps add: staging's references, `apps/wordpress/overlays/onprem-staging/values.yaml` and the Application `wordpress-staging` in `bootstrap/onprem/wordpress-staging.yaml` (step 5.6, whose file names `staging-promotion` assumes), and step 5.3's bump job pointed at them. Until both exist, nothing starts it.

Every pull request that sets a new image or chart digest must pass the required check [`verify-references`](../../.github/workflows/verify-references.yml), which runs `cosign verify` with the identity of `russetleaf-wordpress`'s `build.yml` at `main` on each new `russetleaf-wordpress` reference, from the base branch's copy of `tools/wordpress_promotion.py`. The tool reads every form an Application can set them in (an `oci://` source, a registry path with `chart:`, and the image in value files, `helm.values`, `valuesObject` or `parameters`), refuses a WordPress Application whose chart comes from elsewhere or whose values it cannot read (a value file outside `apps/wordpress/overlays/`, `fileParameters`, and a source with `plugin`, `directory`, `kustomize` or any other key it does not read, which could render an image the check never sees), and leaves other Applications' charts alone, since that identity does not apply to them. The workflow file itself runs from the pull request's merge commit, so a pull request that edits it is judged by its own copy: only the App `russetleaf-promotion`, which has no Workflows permission, is kept out of it, and any other change to it rests on review.

## Taking over russetleaf.dev from `smoke`

The test Application `smoke` (step 4.3, `bootstrap/onprem/smoke.yaml`) stays in this change: its HTTPRoute `smoke-test/smoke` serves the same hostnames on the same Gateway, with the same match (none given, so every path). The Gateway API's precedence rules (`HTTPRouteRule.Matches` in `apis/v1/httproute_types.go`) settle such a tie across Routes by "The oldest Route based on creation timestamp", then "The Route appearing first in alphabetical order by `{namespace}/{name}`", so `smoke`, created first, keeps answering russetleaf.dev while both exist, and WordPress is checked through its Service from inside the cluster until then. A follow-up pull request removes `smoke`, its namespace `smoke-test` and the `apps` project's destination for it once WordPress passes its checks; `wordpress` is then the only Route for the hostnames. Rolling that back restores `smoke` from Git, but `wordpress`, then the older Route, keeps the hostnames until its own route is removed or WordPress's Application is rolled back too. That Cilium applies the timestamp rule is checked on the first sync.

## Before the first sync

The pull request that adds this Application stays a draft until the chart and the image are published and pinned and decision 8 is answered, in this order (CI's `tools/render_manifests.py` renders every Application, and the chart's schema refuses to render without `privacyExports.location`, so the answer comes before the digests let the chart render and before the baseline):

1. **Published:** step 5.1's release workflow in `russetleaf-wordpress` publishes both packages, the image `ghcr.io/russetleaf/russetleaf-wordpress` and the chart `oci://ghcr.io/russetleaf/charts/russetleaf-wordpress`, and its release notes give both digests.
2. **Public:** the operator makes both packages public, since Argo CD and the nodes pull them without a credential: on GitHub, the organization's **Packages** tab, the package, **Package settings**, and under **Danger Zone**, **Change visibility**, **Public** (GitHub: "Once you make a package public, you cannot make it private again."). Checked with `gh api /orgs/russetleaf/packages/container/russetleaf-wordpress --jq .visibility` and `gh api /orgs/russetleaf/packages/container/charts%2Frussetleaf-wordpress --jq .visibility`, each printing `public`.
3. **Decision 8 answered:** the operator's answer to step 5.2's decision 8 written into `overlays/onprem/values.yaml` (`privacyExports.location`). The chart has no default, so until then `helm template` fails the schema (`missing property 'location'`).
4. **Pinned:** both digests filled in, the chart's in `bootstrap/onprem/wordpress.yaml` (`targetRevision`) and the image's in `overlays/onprem/values.yaml` (`image.digest`); both are placeholders of zeros until then. The `apache_exporter` image is already pinned: `v1.1.3` at its multi-architecture index digest, read from `quay.io` on 2026-12-28.
5. **Checkov's baseline regenerated:** with the real chart rendered, `.checkov-manifests.baseline`'s entry for `/rendered/wordpress.yaml` is regenerated from it and checked against the findings it lists today.
6. **Out of draft:** only then does the pull request leave draft for review.

The sync also needs:

- the Secrets Manager entries `rl/onprem/wordpress/media-access-key` and `rl/onprem/wordpress/ses-smtp`, from `russetleaf-infra/envs/onprem` (step 5.2's OpenTofu part);
- the Google group `russetleaf-wordpress-admin@russetleaf.dev`, which receives WordPress's notices to its administrator.

## Rotation

The rotation job ([`platform/secret-rotation/README.md`](../../platform/secret-rotation/README.md)) restarts the Deployment `wordpress` after each change of the database user or Valkey's passwords, and regenerates `wordpress-salts` through its force-sync annotation, which signs everyone out. The Application ignores the restart annotation and the force-sync annotation, so a sync never undoes a rotation.

## Decisions still open

These are marked `PENDING` in the files until the operator answers them in the spec:

- **Decision 8, personal-data exports:** no value yet. `privacyExports.location` is `bucket-root` for option A (the image's must-use plugin `privacy-exports` moves the exports out of `uploads/`) or `uploads` for option B (WordPress's own folder, with a Deny in the bucket policy). The chart has no default, so the Application does not render until the overlay sets the answer, and the plugin refuses every export without it.
- **Decision 4A, user namespaces:** `hostUsers` is left out until a test pod runs with user namespaces on the nodes; then the overlay sets it to `false`.

The administrator's user name `rl-admin` follows the naming standard's rule for WordPress users, `rl-<role>`, decided on 2026-12-27.

## Left for the follow-up pull request

The pull request that removes `smoke` also moves the blackbox Probe `site` ([`probe.yaml`](../../platform/monitoring/base/probe.yaml)) from the smoke page to WordPress's three targets (`/`, `/wp-login.php`, `/wp-json/`, as the Phase 1 design lists) and rewrites [`SiteDown.md`](../../docs/runbooks/SiteDown.md) for WordPress. Until then, `smoke`'s older Route answers russetleaf.dev, so a probe on WordPress's paths would reach `smoke` and `SiteDown` would fire.

## References

- [Phase 1 step 5.2 spec](https://docs.russetleaf.dev/specs/phase-1/5.2-wordpress-deployment/)
- [ADR 1047, in-cluster credentials and rotation](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)
- Argo CD: [sync phases and waves](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/)
