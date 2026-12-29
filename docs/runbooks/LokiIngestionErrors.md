# Runbook: LokiIngestionErrors

- **Alert:** `LokiIngestionErrors`
- **Severity:** warning
- **Components:** Loki (`logging`), Alloy (`logging-host`), the logs bucket `rl-onprem-logs-<suffix>`
- **Related decisions:** [ADR 1005](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1005-loki-alloy-for-logs/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/)

## Summary

Logs are not reaching Loki: Alloy's pushes fail or are dropped, or Prometheus cannot scrape Loki at all (Loki stopped). Alloy retries, so short failures lose nothing; once its retries run out, it drops lines.

## Symptoms

`LokiIngestionErrors` in `#rl-onprem-alerts`; Grafana's Loki queries fail or show nothing recent; `KubeAuditLogMissing` follows after 15 minutes.

## Impact

Logs and the audit alerts delayed, and lost if it lasts beyond Alloy's retries. The audit archive is separate and unaffected. **SEV3**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **Loki's pod:** `kubectl -n logging get pods -o wide`: `logging-loki-0` `2/2` `Running` on `rl-onprem-cp03`. Restarts with `OOMKilled` (`kubectl -n logging describe pod logging-loki-0 | grep -A3 'Last State'`) mean its memory limit; see [improvement I1-39](https://docs.russetleaf.dev/phase-1-russetleaf-dev/improvements/).
2. **Loki's log:**

    ```bash
    kubectl -n logging logs logging-loki-0 -c loki --tail=100 | grep -E 'level=(error|warn)'
    ```

    `AccessDenied` or `InvalidAccessKeyId` from S3: its key (the Secret `logging-loki-s3`); `rate limit` or `ingestion rate`: Loki's limits.
3. **Alloy's side:**

    ```bash
    kubectl -n logging-host logs daemonset/logging-host-alloy -c alloy --all-pods=true --tail=100 | grep -iE 'loki.write|error'
    ```

## Likely causes

- Loki restarting for lack of memory (the audit log's volume, decision 10 of the spec).
- Loki's S3 key refused (rotated or revoked), so it cannot flush.
- Loki's ingestion limits exceeded by a noisy workload.

## Fixes

- **Out of memory** (risk low, reversible, Git): apply option A of the decision log's 2026-12-26 row (the trimmed audit policy), or raise `singleBinary.resources.limits.memory` in `platform/logging/overlays/onprem/values.yaml`.
- **The key refused** (risk low, reversible, command): if the key was replaced or revoked, follow the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/#lokis-and-the-audit-archives-keys). If the Secrets Manager entry `rl/onprem/logging/loki-access-key` already holds a working key, have External Secrets read it again and restart Loki, as a member of `russetleaf-platform-admin@russetleaf.dev` (the `operator` role may annotate no ExternalSecret and patch no StatefulSet; step 4.7, decision 16A), which reads its credentials file only when it starts:

    ```bash
    kubectl -n logging annotate externalsecret logging-loki-s3 force-sync="$(date +%s)" --overwrite
    kubectl -n logging rollout restart statefulset/logging-loki
    kubectl -n logging rollout status statefulset/logging-loki --timeout=300s
    kubectl -n logging logs logging-loki-0 -c loki --since=5m | grep -cE 'AccessDenied|InvalidAccessKeyId'
    ```

    Expected: `annotated`, `restarted`, `statefulset rolling update complete`, then `0`.
- **A noisy workload** (risk low, reversible, Git): drop its lines in Alloy (`stage.drop` in `platform/logging-host/overlays/onprem/values.yaml`).

## Escalation

Down for over an hour: the audit alerts are blind; say so in `#rl-security`.

## Related

[`KubeAuditLogMissing.md`](KubeAuditLogMissing.md); Loki's metrics in Prometheus (`loki_ingester_*`), Alloy's (`loki_write_*`).
