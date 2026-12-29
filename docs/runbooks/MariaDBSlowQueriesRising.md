# Runbook: MariaDBSlowQueriesRising

- **Alert:** `MariaDBSlowQueriesRising`
- **Severity:** warning
- **Components:** the `MariaDB` `mariadb`, WordPress and its plugins
- **Related decisions:** none specific

## Summary

More than one statement a minute has taken longer than `long_query_time` (2 seconds) for 15 minutes. The site slows down, and connections pile up.

## Symptoms

`MariaDBSlowQueriesRising` in `#rl-onprem-alerts`; slow pages; often `MariaDBConnectionsNearLimit` soon after.

## Impact

Degraded: **SEV3**.

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **The running statements:** on the primary, as in [`MariaDBConnectionsNearLimit.md`](MariaDBConnectionsNearLimit.md), with `SELECT ID, USER, TIME, LEFT(INFO, 200) FROM information_schema.PROCESSLIST WHERE COMMAND <> 'Sleep' ORDER BY TIME DESC LIMIT 20`.
2. **What changed:** a plugin or theme update, a new WordPress release, or an import, in `#rl-deploys`.
3. **The cache:** Valkey up and hit ratio normal (`ValkeyDown`); without the object cache WordPress sends many more queries.

## Likely causes

- A plugin's query that uses no index, often after an update.
- The object cache down, so every request queries the database.
- A backup's dump running at the same time (every 6 hours, from the primary).

## Fixes

- **A bad update** (risk low, reversible, Git): roll WordPress back to the previous release.

    **Expected:** once Argo CD has applied it, WordPress's pods `Running` with every container ready, and Check 1 shows no statement running longer than 2 seconds.

- **The cache down** (risk low): follow [`ValkeyDown.md`](ValkeyDown.md).

    **Expected:** Valkey's pod `Running` with every container ready, and the hit ratio back to normal on its dashboard.

- **A runaway statement** (risk medium, command): `KILL <ID>` on the primary as root.

    **Expected:** the statement gone from Check 1's list.

## Escalation

If the site becomes unusable, declare a SEV2 incident.

## Related

[`MariaDBConnectionsNearLimit.md`](MariaDBConnectionsNearLimit.md).
