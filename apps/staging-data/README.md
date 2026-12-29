# apps/staging-data: the staging scrub

The scrub of staging's copy of production's database (Phase 1 [step 5.6](https://docs.russetleaf.dev/specs/phase-1/5.6-on-demand-staging/); [ADR 1029](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1029-on-demand-staging/), [ADR 1036](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1036-compliance-frameworks-and-privacy/)). The staging MariaDB (`platform/mariadb/overlays/onprem-staging`) restores the newest production dump itself, through MariaDB Operator's `bootstrapFrom`; this folder removes the personal data from it before anything else reads it.

## What is here

| Path | What it holds |
| --- | --- |
| `kustomization.yaml` | The ConfigMap `staging-scrub` with the two scripts, synced by the Application `mariadb-staging` |
| `scrub.php` | The scrub and its check, run with `wp eval-file`: stops on any erasure request not yet handled (until step 5.12's erasure log), scrubs users, user meta, comments, options and privacy requests in one transaction, replaces the site's addresses with staging's, and fails on any email address outside `example.invalid` and `russetleaf.dev` in the users, user meta, comments, comment meta and options tables, printing counts only |
| `salts.php` | Throwaway keys and salts for the Job's WP-CLI, which the image's `wp-config.php` needs |
| `job.yaml` | The Job `staging-scrub`, created by the workflow `staging-test` once the restore has completed (decision 4A), with the release's image (`IMAGE_DIGEST` is replaced by `scripts/staging-test/staging-test.sh`), and deleted after it |

## What the scrub leaves

The copy is pseudonymous, not anonymous: user logins and display names remain, and published posts may quote addresses, which the check counts for the run's report rather than failing. The record of processing says so (step 5.12). Every address becomes `user<ID>@example.invalid`, every password a random value nobody knows, and staging sends no mail.

## Running it

Only through the workflow `staging-test` (`onprem-jobs/staging-test.yml`), which runs the steps in order: `mariadb-staging` synced, its `Restore` complete, this Job, and only on its success `wordpress-staging`. A failed scrub or check fails the run, and the run deletes the copy.
