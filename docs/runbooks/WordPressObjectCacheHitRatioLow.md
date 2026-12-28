# Runbook: WordPressObjectCacheHitRatioLow

- **Alert:** `WordPressObjectCacheHitRatioLow`
- **Severity:** warning
- **Components:** WordPress, Redis Object Cache, Valkey in `wordpress`
- **Related decisions:** [ADR 1047](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)

## Summary

WordPress has found less than 80% of what it asked Valkey for, for an hour (`wordpress_object_cache_hit_ratio`, Valkey's keyspace hits over hits and misses since its last start). Pages query MariaDB more and slow down.

## Symptoms

`WordPressObjectCacheHitRatioLow` in `#rl-onprem-alerts`; slower pages; MariaDB's query rate up on the **MariaDB** dashboard.

## Impact

The site is slower, not down. **SEV3**, through [`incident-response.md`](incident-response.md).

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The cache's connection:** `kubectl -n wordpress exec deployment/wordpress -c wordpress -- wp redis status`. `Status: Connected`; otherwise WordPress runs without its cache: follow [`ValkeyDown.md`](ValkeyDown.md).
2. **Evictions and memory:** on the **Valkey** dashboard, evicted keys rising and memory at `maxmemory` mean the cache is too small for the site's data ([`ValkeyMemoryNearLimit.md`](ValkeyMemoryNearLimit.md)).
3. **A recent restart:** `kubectl -n wordpress get pods -l app.kubernetes.io/name=valkey`. A restart in the last hours (a rotation, a node problem) empties the cache, and the ratio climbs back as pages are served.

## Likely causes

- Valkey restarted recently and the cache is still filling.
- `maxmemory` is too small, so keys are evicted before they are read again.
- A plugin or theme change caches values it never reads, or flushes the cache often.

## Fixes

- **Wait after a restart** (no risk): the ratio recovers as pages are served; the alert clears by itself.
- **Raise `maxmemory`** (risk low, reversible, Git): in `platform/valkey/overlays/onprem/values.yaml`, with the container's memory limit, after checking the node's free memory.
- **A recent promotion flushes or bloats the cache** (risk low, reversible, Git): revert it.

## Escalation

None beyond the fixes; if the site is slow enough that visitors notice, declare a SEV2.

## Related

[`ValkeyDown.md`](ValkeyDown.md), [`ValkeyMemoryNearLimit.md`](ValkeyMemoryNearLimit.md).
