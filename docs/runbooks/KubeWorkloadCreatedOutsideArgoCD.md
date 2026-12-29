# Runbook: KubeWorkloadCreatedOutsideArgoCD

- **Alert:** `KubeWorkloadCreatedOutsideArgoCD`
- **Severity:** warning
- **Components:** the API server's audit log, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1034](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1034-kubernetes-threat-model-coverage/) (persistence); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/)

## Summary

A Pod, Deployment, DaemonSet, StatefulSet, ReplicaSet, Job or CronJob was created outside a `*-staging` namespace by an identity other than Argo CD's application controller, the system's controllers, the nodes and the operators that own workloads (the Prometheus Operator, MariaDB Operator).

## Symptoms

`KubeWorkloadCreatedOutsideArgoCD` in `#rl-security`, naming the user, the kind and the namespace.

## Impact

A possible persistence mechanism (a CronJob or DaemonSet left behind): **SEV2**. Expected uses: step 4.6's acceptance test, client pods in tests, and the forensics namespace.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Queries of the audit log run in Grafana (`https://monitoring.russetleaf.dev`), signed in through Dex as a member of `russetleaf-platform-admin@russetleaf.dev`, which alone reaches the organization **Security** (from step 4.7): **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **What was created:**

    ```logql
    {job="kube-audit"} |= `"verb":"create"` | json | stage!="RequestReceived" | user_username="<the user>"
    ```

    `objectRef_resource`, `objectRef_namespace`, `objectRef_name`, `sourceIPs` (read from the line itself: `| json` skips arrays), `userAgent`.
2. **The object now:** `kubectl -n <namespace> get <kind> <name> -o yaml`: its image, command, service account and host access.

## Likely causes

- A test or a manual Job (`kubectl create job --from=cronjob/...`, which runbooks use).
- An operator not yet on the expected list.
- An attacker leaving a workload behind.

## Fixes

- **A test or a manual Job:** delete it once done (risk low, reversible, command).
- **An operator** (risk low, reversible, Git): add its service account to the expected list.
- **Unexplained:** capture the object's YAML and its pods' logs, delete it, revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2 unless something shows data was taken or changed (SEV1), when the identity is unknown, the action was not planned, or the person named denies it. Preserve the evidence first: the audit archive keeps the raw events for a year (`rl-org-k8s-audit-<suffix>` in Log Archive).

## Related

The audit log in Grafana's organization **Security**; the audit archive in Log Archive; [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md).
