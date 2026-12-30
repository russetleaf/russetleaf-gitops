# Runbook: KubeAuditLogMissing

- **Alert:** `KubeAuditLogMissing`
- **Severity:** warning
- **Components:** the API server's audit log, Alloy (`logging-host`), Loki
- **Related decisions:** [ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/); [ADR 1005](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1005-loki-alloy-for-logs/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/)

## Summary

Audit events from fewer than the three control-plane nodes have reached Loki's tenant `security` in the last 15 minutes: one or two nodes are silent, or all three. Each node's audit log is its own stream, with the label `node`, and each API server logs requests every second, so the pipeline is broken for the silent nodes, and every other audit alert misses their requests meanwhile. The label `node` is pending the operator, as a departure from [ADR 1005](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1005-loki-alloy-for-logs/)'s label set: one of the pending decisions in `russetleaf-docs` draft [#521](https://github.com/russetleaf/russetleaf-docs/pull/521) (step 4.6); if it is refused, the alert fires only when all three nodes are silent.

## Symptoms

`KubeAuditLogMissing` in `#rl-security`; often `LokiIngestionErrors` in `#rl-onprem-alerts` at the same time.

## Impact

No audit alerts for the silent nodes' requests until it is fixed; the events are still written on the nodes, and the archive still copies them, so nothing is lost while Talos keeps the files (under a day). **SEV3**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Queries of the audit log run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **Which nodes are silent:** in Grafana, the query `count by (node) (count_over_time({job="kube-audit"}[15m]))`: one row per node still sending; a missing `rl-onprem-cp0<n>` is the node to check in the next steps. No rows: every node is silent, so start with Loki. The query needs the label `node`, pending the operator (one of the pending decisions in `russetleaf-docs` draft [#521](https://github.com/russetleaf/russetleaf-docs/pull/521), step 4.6); without it, check each node's Alloy pod in step 3 instead.
2. **Loki:** `kubectl -n logging get pods`: `logging-loki-0` `2/2` `Running`. If not, follow [`LokiIngestionErrors.md`](LokiIngestionErrors.md).
3. **Alloy on each node:** `kubectl -n logging-host get pods -o wide`: one `Running` pod per node; its log names a file error:

    ```bash
    kubectl -n logging-host logs daemonset/logging-host-alloy -c alloy --all-pods=true --tail=100 | grep -iE 'kube-apiserver.log|permission|error'
    ```

4. **The log on each node:** `for n in 10.10.0.11 10.10.0.12 10.10.0.13; do talosctl -n "${n}" list -l /var/log/audit/kube | grep 'kube-apiserver.log$'; done`: each node's `kube-apiserver.log` with a modification time within the last minute.

## Likely causes

- Loki down (`LokiIngestionErrors` too); every node is silent.
- One node down, or its Alloy pod not running; only that node is silent.
- Alloy unable to read the file: a changed security context, or SELinux turned to enforcing on the nodes (it is permissive today).
- The audit policy removed from Talos's configuration.

## Fixes

- **Loki or Alloy:** fix the component, and the backlog flows once it is back (Alloy resumes from its saved positions).
- **Alloy cannot read the file** (risk low, reversible, Git): restore `DAC_READ_SEARCH` and root in `platform/logging-host/overlays/onprem/values.yaml`.
- **No audit log on the nodes:** restore the `KubeAuditPolicyConfig` patch in `envs/onprem` (russetleaf-infra).

## Escalation

Missing for over an hour with no known cause: treat it as possible tampering, and declare a security incident ([`incident-response.md`](incident-response.md)).

## Related

[`LokiIngestionErrors.md`](LokiIngestionErrors.md); [`K8sAuditArchiveFailed.md`](K8sAuditArchiveFailed.md).
