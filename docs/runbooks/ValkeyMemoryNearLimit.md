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

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **Memory and evictions:** the Valkey dashboard (`rl-valkey`): memory used, evictions and hit ratio over the last day.
2. **The pod's limit:** `kubectl -n wordpress top pod -l app.kubernetes.io/name=valkey --containers` against the `valkey` container's 256 Mi limit.

    **Expected:** one pod, its `valkey` container's `MEMORY(bytes)` below `256Mi`, normally a little above `maxmemory` (192 MB). A value close to `256Mi` means the container itself nears its limit, and the kernel would stop it, not only evict keys.

## Likely causes

- The site's content outgrew the cache: expected as it grows.
- A plugin caching large or never-expiring values.

## Fixes

- **Growth** (risk low, Git): raise `maxmemory` in `extraConfig` and the memory limit together in `platform/valkey/overlays/onprem/values.yaml`, keeping `maxmemory` about 75% of the limit. Once Argo CD has applied it: `kubectl -n wordpress rollout status deployment/valkey`.

    **Expected:** the rollout status ends `successfully rolled out`; the new pod `Running` with every container ready; Check 2 shows the new limit's headroom, and the alert resolves. The cache starts empty, as after any restart.

- **A plugin's values** (risk low): flush the cache (`wp cache flush` in WordPress) after fixing the plugin.

    **Expected:** `Success: The cache was flushed.`; memory used on the dashboard drops and stays below 90% of `maxmemory`.

## Escalation

None.

## Related

[`ValkeyDown.md`](ValkeyDown.md).
