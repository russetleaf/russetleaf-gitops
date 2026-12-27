# Runbook: ValkeyMemoryNearLimit

- **Alert:** `ValkeyMemoryNearLimit`
- **Severity:** warning
- **Components:** Valkey (the `Deployment` `valkey` in `wordpress`)
- **Related decisions:** [ADR 1047](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)

## Summary

Valkey has used more than 90% of its `maxmemory` (192 MB) for 15 minutes. It evicts the least recently used keys (`allkeys-lru`), so the cache keeps working, but its hit ratio falls.

## Symptoms

`ValkeyMemoryNearLimit` in `#rl-onprem-alerts`; `redis_evicted_keys_total` rising on the Valkey dashboard.

## Impact

Slightly degraded: **SEV3**, often none for users.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **Memory and evictions:** the Valkey dashboard (`rl-valkey`): memory used, evictions and hit ratio over the last day.
2. **The pod's limit:** `kubectl -n wordpress top pod -l app.kubernetes.io/name=valkey` against the container's 256 Mi limit.

## Likely causes

- The site's content outgrew the cache: expected as it grows.
- A plugin caching large or never-expiring values.

## Fixes

- **Growth** (risk low, Git): raise `maxmemory` in `extraConfig` and the memory limit together in `platform/valkey/overlays/onprem/values.yaml`, keeping `maxmemory` about 75% of the limit.
- **A plugin's values** (risk low): flush the cache (`wp cache flush` in WordPress) after fixing the plugin.

## Escalation

None.

## Related

[`ValkeyDown.md`](ValkeyDown.md).
