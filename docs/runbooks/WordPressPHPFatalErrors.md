# Runbook: WordPressPHPFatalErrors

- **Alert:** `WordPressPHPFatalErrors` (a Loki rule on the tenant `apps`)
- **Severity:** warning
- **Components:** WordPress, its CronJob and first-run Job, Loki's ruler
- **Related decisions:** [ADR 1005](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1005-loki-alloy-for-logs/)

## Summary

WordPress logged at least one `PHP Fatal error` in the last 5 minutes, in the web pods, the CronJob `wordpress-cron` or the Job `wordpress-install`. The request, event or install that hit it failed.

## Symptoms

`WordPressPHPFatalErrors` in `#rl-onprem-alerts`; a blank page or a `500` for some URLs; possibly `WordPressCronBacklog`.

## Impact

Depends on what fails: one page or feature (**SEV3**), every page (**SEV1**, with `SiteDown`), through [`incident-response.md`](incident-response.md).

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The errors:** in Grafana's Explore view on the Loki data source, this query over the last hour:

    ```text
    {namespace="wordpress"} |= "PHP Fatal error"
    ```

    Each line names the file and line; a path under `wp-content/plugins/` or `wp-content/themes/` names the plugin or theme.
2. **When it started:** compare the first error's time with the last promotion (`argocd app history wordpress --core`).
3. **Memory:** `Allowed memory size ... exhausted` means a request needed more than PHP's `memory_limit`, 128M (134217728 bytes), which Apache fixes for its workers with `php_admin_value`, so neither WordPress (its 256M `WP_MAX_MEMORY_LIMIT` for the admin screens is turned off by it) nor a plugin can raise it. The value a worker runs with is on the metrics listener: `wordpress_php_memory_limit_bytes`, and `wordpress_php_memory_limit_changeable` at `0`. ImageMagick's memory while resizing an upload is outside PHP's heap and does not raise this error; a pod killed for memory (`OOMKilled` in `kubectl -n wordpress describe pod`) is that case instead.

## Likely causes

- A promotion brought a plugin, theme or core change with an error.
- A request that needs more memory than `memory_limit` (a large image upload, an export).
- A missing PHP extension or setting after an image change.

## Fixes

- **A recent promotion caused it** (risk low, reversible, Git): revert the promotion's pull request; the database is untouched.
- **A single request type exhausts memory** (risk low, reversible, image): fix the cause in `russetleaf-wordpress`. Raising the limit instead changes three places together, in one pull request and a new release: `memory_limit` in `config/php/russetleaf.ini`, `php_admin_value memory_limit` in `config/apache/russetleaf.conf`, and the WordPress container's `resources.wordpress.limits.memory` in `chart/values.yaml`, recomputed from the budget written above it (10 workers at the new heap, plus their measured memory outside it, OPcache, Apache's parent and the two memory-backed `emptyDir`s, with headroom). The container-structure test and the Compose smoke test check 128M, so they change in the same pull request. A higher `memory_limit` with the old container limit lets a busy pod be killed for memory before PHP refuses the request.

## Escalation

Declare a SEV1 if every page fails (then `SiteDown` fires too), a SEV3 otherwise.

## Related

[`SiteDown.md`](SiteDown.md), [`WordPressCronBacklog.md`](WordPressCronBacklog.md).
