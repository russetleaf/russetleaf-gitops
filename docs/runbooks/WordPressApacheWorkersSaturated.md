# Runbook: WordPressApacheWorkersSaturated

- **Alert:** `WordPressApacheWorkersSaturated`
- **Severity:** warning
- **Components:** WordPress's Apache, the `apache_exporter` sidecar, MariaDB
- **Related decisions:** [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/)

## Summary

A WordPress pod has had 8 or more of its 10 Apache workers busy for 10 minutes (`apache_workers{state="busy"}`, from `mod_status`). New requests wait for a free worker, then time out at the gateway.

## Symptoms

`WordPressApacheWorkersSaturated` in `#rl-onprem-alerts`, naming the pod; slow pages, then `504` responses; possibly `SiteDown` as well.

## Impact

The site slows down and may fail requests: **SEV2** while pages time out, **SEV3** otherwise, through [`incident-response.md`](incident-response.md).

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **Load or slowness:** compare the request rate with the response time on the **Site availability** dashboard. More requests than usual (a crawler, an attack) differ from the same requests answered slower (a slow database or cache).
2. **What the workers are doing:** `kubectl -n wordpress exec deployment/wordpress -c wordpress -- php -r 'echo file_get_contents("http://127.0.0.1:8080/server-status?auto");'`. `BusyWorkers` near 10, and the request lines show which URLs hold them.
3. **The database and cache:** MariaDB's slow queries on the **MariaDB** dashboard ([`MariaDBSlowQueriesRising.md`](MariaDBSlowQueriesRising.md)), and `wp redis status` as in [`WordPressObjectCacheHitRatioLow.md`](WordPressObjectCacheHitRatioLow.md).
4. **The pod's resources:** `kubectl -n wordpress top pod -l app.kubernetes.io/name=wordpress`. Memory near the 768 Mi limit means more workers would not fit.

## Likely causes

- A traffic spike or a crawler, which Cloudflare's rate limit and WAF did not stop.
- Slow queries or a missing cache, so each request holds its worker longer.
- A slow outside call from a plugin (refused by the network policy, it waits for its timeout).

## Fixes

- **Block the traffic at the edge** (risk low, reversible, Cloudflare): a WAF or rate-limiting rule for the source, as Cloudflare's dashboard shows it.
- **Fix the slow dependency:** the MariaDB or Valkey runbook above.
- **More workers** (risk medium, reversible, Git): raise `apache.maxRequestWorkers` in `apps/wordpress/overlays/onprem/values.yaml` and the threshold in `apps/wordpress/base/rules/wordpress.yaml` together, keeping workers x 3 + 2 under MariaDB's 50 connections per user and the pods' memory limit.

## Escalation

Declare a SEV2 if pages time out for visitors.

## Related

[`SiteDown.md`](SiteDown.md), [`MariaDBConnectionsNearLimit.md`](MariaDBConnectionsNearLimit.md).
