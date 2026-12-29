# apps/smoke-tests: staging's smoke tests and DAST scan

The tests a release passes on staging before it can be promoted (Phase 1 [step 5.6](https://docs.russetleaf.dev/specs/phase-1/5.6-on-demand-staging/); [ADR 1029](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1029-on-demand-staging/)): the smoke tests, in the release's own image, and an OWASP ZAP baseline scan through Cloudflare.

## What is here

| Path | What it holds |
| --- | --- |
| `kustomization.yaml` | The ConfigMaps `staging-smoke` and `staging-zap` and the ExternalSecret `staging-zap-service-token`, synced by the Application `wordpress-staging` |
| `smoke.php` | The smoke tests, run with `wp eval-file`: pages through the Gateway, an upload to the staging bucket, `wp core verify-checksums`, `wp plugin verify-checksums --all` (a "skipping" warning fails), the image's file manifest, the plugins against `expected-plugins.txt`, `wp core update-db`, and a REST request with an application password |
| `expected-plugins.txt` | The must-use plugins, loaded plugins and drop-ins the release must run; changed with any plugin |
| `smoke-job.yaml` | The Job `staging-smoke`, created by the workflow `staging-test` with the release's image |
| `zap.yaml` | ZAP's Automation Framework plan: the service token's two headers (Replacer, staging only), the missing-security-header rules raised to High (10038-1 kept at Medium while the policy is report-only), the traditional spider for a minute, the passive scan, the `traditional-json` report and the exit status; no active scan |
| `zap-job.yaml` | The Job `staging-zap`, ZAP's stable image pinned by digest, which prints the report for the run's results and passes on exit codes 0 and 2 |
| `externalsecret.yaml` | The Cloudflare Access service token `rl-onprem-staging-test`, from Secrets Manager, for ZAP only |

The PHP errors in the staging pods' logs, the soak and the deletion are the workflow's own steps (`scripts/staging-test/staging-test.sh`).

## Adding a plugin

A release that adds a plugin changes, in `russetleaf-gitops`, `expected-plugins.txt` and adds the plugin's own check to `smoke.php` (for example, that a form submits), in the same pull request as the staging bump, or the smoke tests fail.

## Not yet confirmed

Three points of ZAP's plan are confirmed at the first run (spec, ZAP): that `${VAR}` resolves in a Replacer rule's `replacementString` without the value appearing in ZAP's output, whether the rule's `url` regular expression must match the whole URL, and the exit code for the plan's own warnings with `exitStatus` set. Also: that ZAP runs with its home on an `emptyDir` volume (`-dir`) and a read-only root filesystem, and that `-Xmx1g` bounds its memory.
