# Runbook: roll back an application

- **Alert:** none (a runbook for a situation, not an alert)
- **Severity:** critical
- **Components:** Argo CD, the Application `wordpress`, the promotion pipeline (`staging-promotion`), the PreSync backup `wordpress-presync`, the PostSync Job `wordpress-update-db`
- **Related decisions:** [ADR 1016, rollback strategy](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1016-rollback-strategy/), [ADR 1063, change management](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1063-change-management/)

> [!WARNING]
> Draft, not yet rehearsed. The findings of the verifier (2026-12-28) are applied. Step 5.7 wrote the WordPress promotion's paths, including the schema-change path; step 7.8 completes the runbook (the summarizer from Phase 2, the other cases) and rehearses it monthly in staging.

## Summary

A promotion of `russetleaf-wordpress` reached production and broke the site. A promotion is a pull request that changed two digests, so the rollback is a revert of that pull request in Git, which Argo CD applies after a fresh PreSync backup. When the promotion carried the label `schema-change` and the PostSync Job `wordpress-update-db` upgraded the database, the older code would run on the newer schema: then either fix forward or restore the database from the backup the promotion's own sync took, with [`rollback-data.md`](rollback-data.md).

## Symptoms

- `SiteDown`, `WordPressPHPFatalErrors` or Argo CD's "app degraded" notice in `#rl-deploys` soon after a merged pull request titled `Promote russetleaf-wordpress <version> to production`.
- Errors or a "Database Update Required" screen on russetleaf.dev or in its admin screens.

## Impact

The site is down or degraded for every visitor (SEV1 when down, SEV2 when degraded, in [`incident-response.md`](incident-response.md)). With a schema change, every minute before a restore adds comments and edits that a restore would lose.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`), the operator's kubeconfig, and `gh` signed in. Every block sets what it needs itself, since a logged block runs in a child shell.

First, a read-only check of the cluster and the GitHub sign-in the steps act on:

```bash
kubectl config current-context
gh auth status 2>&1 | grep -E 'Logged in to github.com'
```

Expected: `admin@rl-onprem`, then `✓ Logged in to github.com account …`. Another context means the kubeconfig points elsewhere: stop and switch to `admin@rl-onprem` first.

1. Which digest production runs, and the Application's state:

    ```bash
    kubectl -n wordpress get deploy wordpress -o jsonpath='{.spec.template.spec.containers[?(@.name=="wordpress")].image}{"\n"}'
    kubectl -n argocd get application wordpress -o jsonpath='{.status.sync.revision} {.status.sync.status} {.status.health.status} {.status.operationState.startedAt}{"\n"}'
    ```

    Expected: the image's digest is the one the promotion pull request set; the last line gives the commit, the sync and health status, and when the last sync started (UTC); a restore finds the promotion's own sync from the Application's history ([`rollback-data.md`](rollback-data.md), Checks).

2. The promotion pull request and its label:

    ```bash
    gh pr list --repo russetleaf/russetleaf-gitops --state merged --search 'Promote russetleaf-wordpress in:title' --limit 100 --json number,title,mergedAt,labels --jq 'sort_by(.mergedAt) | .[-3:] | .[] | "\(.number) \(.mergedAt) \(.title) \([.labels[].name] | join(","))"'
    ```

    Expected: the three newest promotions, sorted by their merge time, oldest first (`gh pr list --search` does not guarantee the order of its results); the last line is the promotion that broke the site; `schema-change` at its end means the release raised `$wp_db_version`.

3. Whether the database was upgraded:

    ```bash
    kubectl -n wordpress logs job/wordpress-update-db
    ```

    Expected: the Job's dry-run report first, `Performing a dry run, with no database modification.`, then one of:

    - `Success: WordPress database already at latest db version <n>.` and `No database upgrade to do`: no schema change applied;
    - `Success: WordPress database will be upgraded from db version <old> to <new>.`, then WP-CLI's `Success: WordPress database upgraded successfully from db version <old> to <new>.`: applied.

    The wording is WP-CLI's (`Core_Command.php` in `wp-cli/core-command`) and the Job's own (`chart/templates/update-db-job.yaml` in `russetleaf-wordpress`). `WordPress is not installed yet: no database upgrade to do` appears only on a site never installed, never in production.

## Likely causes

1. A defect in the release that staging's tests did not reach.
2. A difference between staging's scrubbed copy and production's data.
3. A schema upgrade that fails or misbehaves on production's data.

## Fixes

**Revert the promotion (no schema change applied).** Risk: low. Reversible: yes. A Git change.

1. On `https://github.com/russetleaf/russetleaf-gitops`, under the repository name select **Pull requests**, then **Closed**, and open the promotion pull request from Checks step 2 (its number is on that step's last line). Near the bottom of the pull request, select **Revert**. GitHub's [reverting a pull request](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/incorporating-changes-from-a-pull-request/reverting-a-pull-request): "Near the bottom of the pull request, click Revert", and "If the Revert option isn't displayed, you need to ask the repository administrator for write permissions". GitHub then opens the page for a new pull request from a branch `revert-<number>-…`; its button is not named on that page of GitHub's documentation: it is the green **Create pull request** button under the title and body fields. Before selecting it, fill in the body's **Change** section as an emergency change, linking the incident thread.
2. Wait for the required checks (`verify-references` passes, since the previous digests were verified when they were promoted). Expected: the merge box at the bottom of the pull request shows that all checks have passed, with `verify-references` among them. Then scroll down to the bottom of the pull request and merge it. GitHub's [merging a pull request](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/incorporating-changes-from-a-pull-request/merging-a-pull-request) gives the squash merge "by clicking the merge dropdown menu, selecting **Squash and merge**, and then clicking **Squash and merge**", then "Click **Confirm merge**, **Confirm squash and merge**, or **Confirm rebase and merge**." The repository allows squash merging only ([GitHub organization setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/github-organization/), Part 8), so the screen most likely shows a single **Squash and merge** button with no dropdown: select it. The page then lists, before the confirm button: "If prompted, type a commit message, or accept the default message", and "If you have more than one email address associated with your account on GitHub, click the email address drop-down menu"; accept the default commit message (the pull request's title) and keep the default email address, then select **Confirm squash and merge**. Expected: the pull request shows **Merged**.
3. Argo CD syncs: the PreSync backup first, then the previous image and chart. Check with the commands of Checks step 1 that the image's digest is the previous one and the Application is `Synced` and `Healthy`.

**Fix forward (schema change applied, site partly working).** Risk: medium. Reversible: yes. A change in `russetleaf-wordpress`.

A fix released through the pipeline keeps every comment and edit made since the rollout. Choose it when the site answers and the defect can be fixed within the incident's target; the promotion pull request of the fix is merged as an emergency change.

**Restore and roll back (schema change applied, site down or data damaged).** Risk: high: comments and edits made since the rollout are lost. Reversible: no. A Git change and commands.

1. Revert the promotion as in the first fix. The older code then runs on the newer schema; the PostSync Job leaves the database alone, since it never lowers the db version.
2. Restore the database from the dump `wordpress-presync` took before the bad rollout, with [`rollback-data.md`](rollback-data.md)'s Checks, which find that dump in the bucket, and its "Restore before a promotion" section, which turns automatic sync off for the restore and back on after it. A hand-off copies those steps in rather than pointing to them.
3. Record in the incident thread the window of lost data (from the bad sync's start to the restore).

## Escalation

Declare an incident in `#rl-critical` as soon as the site is down. A restore that fails goes to [`rollback-data.md`](rollback-data.md)'s escalation.

## Related

- [`rollback-data.md`](rollback-data.md)
- `apps/wordpress/README.md`, "Sync order" and "Promotion"
- The promotion pipeline: `.github/workflows/staging-promotion.yml`
