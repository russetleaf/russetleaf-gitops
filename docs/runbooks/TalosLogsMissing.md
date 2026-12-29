# Runbook: TalosLogsMissing

- **Alert:** `TalosLogsMissing`
- **Severity:** warning
- **Components:** Talos's log destination (`machine.logging`), Alloy (`logging-host`), Loki
- **Related decisions:** [ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/); [ADR 1005](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1005-loki-alloy-for-logs/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/), decision 7; the [step 4.7 spec](https://docs.russetleaf.dev/specs/phase-1/4.7-cluster-access/), decision 12B

## Summary

Talos service logs from fewer than the three nodes have reached Loki's tenant `apps` in the last 15 minutes: one or two nodes are silent, or all three. Talos sends its services' logs as JSON lines to Alloy's port 5170 on the same node (`machine.logging` in `envs/onprem`), and Alloy puts each line's node in its structured metadata, `node`. `apid`'s lines take the same path to the tenant `security`, so while a node is silent, [`TalosAdminRoleUsed.md`](TalosAdminRoleUsed.md)'s alert cannot see that node's Talos API requests.

## Symptoms

`TalosLogsMissing` in `#rl-security`; often `LokiIngestionErrors` in `#rl-onprem-alerts` at the same time, or `KubeAuditLogMissing` when Alloy on the node is down.

## Impact

No `TalosAdminRoleUsed` alert for the silent nodes, and no Talos service logs in Grafana for them, until it is fixed. Lines Talos could not deliver meanwhile may never reach Loki; the services' recent logs stay readable on the node with `talosctl logs <service>`. **SEV3**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`), the operator's kubeconfig and the daily `os:reader` talosconfig (`~/.talos/config`, which may call `Logs` and `List`). Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in through Dex: **Explore**, the main organization, data source **Loki**.

1. **Which nodes are silent:** this query gives one row per node still sending; a missing `rl-onprem-cp0<n>` is the node to check in the next steps. No rows: every node is silent, so start with Loki.

    ```logql
    count by (node) (count_over_time({job="talos"} | node != "" [15m]))
    ```

2. **Loki:** `kubectl -n logging get pods`: `logging-loki-0` `2/2` `Running`. If not, follow [`LokiIngestionErrors.md`](LokiIngestionErrors.md).
3. **Alloy on each node:** `kubectl -n logging-host get pods -o wide`: one `Running` pod per node; its log names a listener error:

    ```bash
    kubectl -n logging-host logs daemonset/logging-host-alloy -c alloy --all-pods=true --tail=100 | grep -iE 'syslog|5170|error'
    ```

4. **Talos on the silent node** (`10.10.0.11`, `10.10.0.12` or `10.10.0.13` for `rl-onprem-cp01` to `cp03`): `talosctl -n <node address> logs machined --tail 20` shows recent lines, so the services run and log; the same for `apid`.

## Likely causes

- Loki down (`LokiIngestionErrors` too); every node is silent.
- One node down, or its Alloy pod not running or restarting; only that node is silent.
- Alloy's syslog listener refused by a change to its configuration, or by an Alloy upgrade (the raw format of `loki.source.syslog` is experimental: spec 4.6, decision 7).
- The `machine.logging` destination removed or changed in `envs/onprem`.
- The line format changed in a Talos upgrade, so Alloy's JSON stage no longer finds `talos-service` (lines arrive, but without `app`; the query in step 1 still counts them).

## Fixes

- **Loki or Alloy:** fix the component; read any gap on the node with `talosctl logs <service>` if needed.
- **Alloy's listener** (risk low, reversible, Git): restore the `loki.source.syslog` component labelled `talos` and its host port 5170 in `platform/logging-host/overlays/onprem/values.yaml`.
- **No log destination on the nodes:** restore the `machine.logging` destination `tcp://127.0.0.1:5170/` in `envs/onprem` (russetleaf-infra), applied through its pull request.

## Escalation

Missing for over an hour with no known cause: treat it as possible tampering, since it also hides `os:admin` use on the silent node, and declare a security incident ([`incident-response.md`](incident-response.md)).

## Related

[`TalosAdminRoleUsed.md`](TalosAdminRoleUsed.md); [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md), the same alert for the API server's audit log; [`LokiIngestionErrors.md`](LokiIngestionErrors.md).
