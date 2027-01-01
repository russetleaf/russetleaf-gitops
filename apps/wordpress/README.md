# WordPress on rl-onprem

russetleaf.dev, deployed by the Application `wordpress` ([`bootstrap/onprem/wordpress.yaml`](../../bootstrap/onprem/wordpress.yaml)) from the `russetleaf-wordpress` chart, which the [`russetleaf-wordpress`](https://github.com/russetleaf/russetleaf-wordpress) repo builds and publishes with its image (at `oci://ghcr.io/russetleaf/charts/russetleaf-wordpress`). Built in Phase 1 [step 5.2](https://docs.russetleaf.dev/specs/phase-1/5.2-wordpress-deployment/).

## What is here

| Path | What it holds |
| --- | --- |
| `overlays/onprem/values.yaml` | The chart's values on rl-onprem, and nothing else: the site's hostnames, the media bucket and hostname, the SMTP endpoint, two replicas over the node roles, Apache's workers, the image's digest |
| `base/externalsecrets.yaml` | The Secrets the chart mounts that no other Application makes: `wordpress-salts` (generated in the cluster), `wordpress-media-access-key` and `wordpress-ses-smtp` (from Secrets Manager) |
| `base/rules/` | The alerts `WordPressCronBacklog`, `WordPressObjectCacheHitRatioLow` and `WordPressApacheWorkersSaturated`, with their `promtool` tests |

The chart makes the rest: the Deployment `wordpress` with the `apache_exporter` sidecar, the Service, the PodDisruptionBudget, the CronJob `wordpress-cron`, the first-run Job `wordpress-install`, the HTTPRoute, the CiliumNetworkPolicy and the ServiceMonitor. The Secrets `wordpress-db-active` and `valkey-users` come from step 4.5's Applications `secret-rotation` and `valkey`, the namespace and its labels from `mariadb`. The log alert `WordPressPHPFatalErrors` is a Loki rule, `platform/logging/base/rules/wordpress.yaml`, on the branch `agent/5.2-loki-wordpress-rules`, which follows step 4.6's pull request #106, since that folder and its `kustomization.yaml` come with step 4.6 (PENDING: step 5.2 decision 22, the alert-rules skip; see "Decisions still open").

## Sync order

On every sync, Argo CD applies the Application in this order:

1. **Wave -1:** the ExternalSecrets, the ServiceAccount and the network policy. Argo CD counts an ExternalSecret healthy only once its `Ready` condition is `True`, so the next wave starts once the Secrets exist.
2. **Wave 0:** the Deployment, the Service, the CronJob, the PodDisruptionBudget, the ServiceMonitor, and the Job `wordpress-install`, an Argo CD `Sync` hook. On an empty database the Job runs `wp core install --quiet --skip-email`, so the generated administrator password is printed nowhere; on an installed site it skips the install. On every sync it then sets the permalink structure `/%postname%/` with `wp rewrite structure`, only when it differs (step 8.9's posts are at `https://russetleaf.dev/<slug>/`). The pods' readiness check, `/readyz`, fails until WordPress is installed, so the Deployment is healthy only once the Job has installed the site.
3. **Wave 1:** the HTTPRoute `wordpress` for russetleaf.dev and www.russetleaf.dev, created only once wave 0 is healthy and the Job has completed. A failed install stops the sync before the route exists, and the image refuses `/wp-admin/install.php` (`403`) in any case.

## Taking over russetleaf.dev from `smoke`

The test Application `smoke` (step 4.3, `bootstrap/onprem/smoke.yaml`) stays in this change: its HTTPRoute `smoke-test/smoke` serves the same hostnames on the same Gateway, with the same match (none given, so every path). The Gateway API's precedence rules (`HTTPRouteRule.Matches` in `apis/v1/httproute_types.go`) settle such a tie across Routes by "The oldest Route based on creation timestamp", then "The Route appearing first in alphabetical order by `{namespace}/{name}`", so `smoke`, created first, keeps answering russetleaf.dev while both exist, and WordPress is checked through its Service from inside the cluster until then. A follow-up pull request removes `smoke`, its namespace `smoke-test` and the `apps` project's destination for it once WordPress passes its checks; `wordpress` is then the only Route for the hostnames. Rolling that back restores `smoke` from Git, but `wordpress`, then the older Route, keeps the hostnames until its own route is removed or WordPress's Application is rolled back too. That Cilium applies the timestamp rule is checked on the first sync.

## Before the first sync

The pull request that adds this Application stays a draft until the chart and the image are published and pinned, in this order (CI's `tools/render_manifests.py` renders every Application once the chart's digest is set, so the digests come before the baseline):

1. **Published:** step 5.1's release workflow in `russetleaf-wordpress` publishes both packages, the image `ghcr.io/russetleaf/russetleaf-wordpress` and the chart `oci://ghcr.io/russetleaf/charts/russetleaf-wordpress`, and its release notes give both digests.
2. **Public:** the operator makes both packages public, since Argo CD and the nodes pull them without a credential: on GitHub, the organization's **Packages** tab, the package, **Package settings**, and under **Danger Zone**, **Change visibility**, **Public** (GitHub: "Once you make a package public, you cannot make it private again."). Checked with `gh api /orgs/russetleaf/packages/container/russetleaf-wordpress --jq .visibility` and `gh api /orgs/russetleaf/packages/container/charts%2Frussetleaf-wordpress --jq .visibility`, each printing `public`.
3. **Pinned:** both digests filled in, the chart's in `bootstrap/onprem/wordpress.yaml` (`targetRevision`) and the image's in `overlays/onprem/values.yaml` (`image.digest`); both are placeholders of zeros until then. The `apache_exporter` image is already pinned: `v1.1.3` at its multi-architecture index digest, read from `quay.io` on 2026-12-28.
4. **Checkov's baseline regenerated:** with the real chart rendered, `.checkov-manifests.baseline`'s entry for `/rendered/wordpress.yaml` is regenerated from it and checked against the findings it lists today.
5. **Out of draft:** only then does the pull request leave draft for review.

The sync also needs:

- the Secrets Manager entries `rl/onprem/wordpress/media-access-key` and `rl/onprem/wordpress/ses-smtp`, from `russetleaf-infra/envs/onprem` (step 5.2's OpenTofu part);
- the Google group `russetleaf-wordpress-admin@russetleaf.dev`, which receives WordPress's notices to its administrator.

## Rotation

The rotation job ([`platform/secret-rotation/README.md`](../../platform/secret-rotation/README.md)) restarts the Deployment `wordpress` after each change of the database user or Valkey's passwords, and regenerates `wordpress-salts` through its force-sync annotation, which signs everyone out. The Application ignores the restart annotation and the force-sync annotation, so a sync never undoes a rotation.

## Decisions still open

These are marked `PENDING` in the files until the operator answers them in the spec:

- **Decision 11, WordPress core's HMAC-MD5 in `wp_hash` (cryptography):** pending the operator. Option A accepts it as a controlled deviation; option B, the brief's recommendation, overrides `wp_hash()` with SHA-256 in a must-use plugin. Until it is answered, the Application `wordpress` syncs only by hand (`bootstrap/onprem/wordpress.yaml`).
- **Decision 22, the alert-rules skip:** pending the operator. It asks whether the test `RepoRulesTest` (`tools/tests/test_test_alert_rules.py`) skips a rules folder that holds only Loki ruler ConfigMaps, or whether the Loki rules move, or follow step 4.6. Built for now as the brief's option C, with the test unchanged and `WordPressPHPFatalErrors` on the branch `agent/5.2-loki-wordpress-rules`, which follows step 4.6's pull request #106. That is not yet the operator's answer, and this pull request is not merged before it.

Decision 4, user namespaces, was answered 4A on 2026-12-27 (test them now): `hostUsers` is left out until a test pod runs with user namespaces on the nodes; then the overlay sets it to `false`.

The administrator's user name `rl-admin` follows the naming standard's rule for WordPress users, `rl-<role>`, decided on 2026-12-27.

## Left for the follow-up pull request

The pull request that removes `smoke` also moves the blackbox Probe `site` ([`probe.yaml`](../../platform/monitoring/base/probe.yaml)) from the smoke page to WordPress's three targets (`/`, `/wp-login.php`, `/wp-json/`, as the Phase 1 design lists) and rewrites [`SiteDown.md`](../../docs/runbooks/SiteDown.md) for WordPress. Until then, `smoke`'s older Route answers russetleaf.dev, so a probe on WordPress's paths would reach `smoke` and `SiteDown` would fire.

## References

- [Phase 1 step 5.2 spec](https://docs.russetleaf.dev/specs/phase-1/5.2-wordpress-deployment/)
- [ADR 1047, in-cluster credentials and rotation](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)
- Argo CD: [sync phases and waves](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/)
