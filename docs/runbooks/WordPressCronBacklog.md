# Runbook: WordPressCronBacklog

- **Alert:** `WordPressCronBacklog`
- **Severity:** warning
- **Components:** the CronJob `wordpress-cron` in `wordpress`, WordPress, MariaDB
- **Related decisions:** [Phase 1 step 5.2, decision 3A](https://docs.russetleaf.dev/specs/phase-1/5.2-wordpress-deployment/)

## Summary

WP-Cron events have been overdue for 20 minutes. Page views never run WP-Cron (`DISABLE_WP_CRON`); the CronJob `wordpress-cron` runs `wp cron event run --due-now` every 5 minutes, so it is failing, not scheduled, or a single event is failing every run.

## Symptoms

`WordPressCronBacklog` in `#rl-onprem-alerts`; `wordpress_cron_overdue_events` above zero on Grafana's Explore view. Scheduled posts stay unpublished, and WordPress's own cleanups (expired personal-data exports among them) do not run.

## Impact

Nothing visitors see at once; scheduled work waits. **SEV3**, through [`incident-response.md`](incident-response.md).

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The CronJob's runs:**

    ```bash
    kubectl -n wordpress get cronjob wordpress-cron
    kubectl -n wordpress get jobs -l app.kubernetes.io/component=cron --sort-by=.metadata.creationTimestamp
    ```

    `LAST SCHEDULE` within the last 5 minutes and recent Jobs `Complete`. `SUSPEND` `True`, or no Job for longer than 5 minutes, means it is not scheduled.
2. **A failed run's log:** `kubectl -n wordpress logs job/<failed job>`. A PHP error names the event's hook or the plugin; `Error establishing a database connection` points at MariaDB ([`MariaDBDown.md`](MariaDBDown.md)).
3. **The overdue events:** `kubectl -n wordpress exec deployment/wordpress -c wordpress -- wp cron event list --fields=hook,next_run_relative`. Events whose next run is in the past and stays there are failing.

## Likely causes

- The CronJob's pods fail: the database or a mounted Secret is missing, or the image changed.
- One event's callback fails at every run (a plugin's hook, after a promotion).
- The CronJob was suspended by hand and never resumed.

## Fixes

- **A recent promotion broke an event** (risk low, reversible, Git): revert the promotion's pull request.
- **The CronJob is suspended** (risk low, reversible, command): `kubectl -n wordpress patch cronjob wordpress-cron -p '{"spec":{"suspend":false}}'`; Argo CD's self-heal also restores it from Git.
- **Run the due events once by hand** (risk low, command): `kubectl -n wordpress create job --from=cronjob/wordpress-cron wordpress-cron-manual-$(date +%s)`, then check 1.

## Escalation

If events stay overdue for a day, declare a SEV3 and record it in the incident thread.

## Related

[`WordPressPHPFatalErrors.md`](WordPressPHPFatalErrors.md), [`MariaDBDown.md`](MariaDBDown.md).
