# Runbook: KubeTokenSecretCreated

- **Alert:** `KubeTokenSecretCreated`
- **Severity:** warning
- **Components:** the API server's audit log, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1034](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1034-kubernetes-threat-model-coverage/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/)

## Summary

A long-lived service-account token was created. The audit policy logs Secrets at the Metadata level, without their type, so the alert watches for the controller manager updating a Secret, which it does to fill in the token of a new `kubernetes.io/service-account-token` Secret. Such a token never expires; Kyverno is to refuse them from step 6.1.

## Symptoms

`KubeTokenSecretCreated` in `#rl-security`, naming the namespace and the Secret.

## Impact

A credential that lasts until deleted: **SEV2** if nobody planned it.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Queries of the audit log run in Grafana (`https://monitoring.russetleaf.dev`), signed in through Dex as a member of `russetleaf-platform-admin@russetleaf.dev`, which alone reaches the organization **Security** (from step 4.7): **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **Who created the Secret:**

    ```logql
    {job="kube-audit"} |= `"resource":"secrets"` | json | stage!="RequestReceived" | objectRef_name="<the Secret>" | verb="create"
    ```

    The `user_username` that created it, `sourceIPs` (read from the line itself: `| json` skips arrays), `userAgent`.
2. **The Secret's type and service account,** without its value: `kubectl -n <namespace> get secret <name> -o jsonpath='{.type} {.metadata.annotations.kubernetes\.io/service-account\.name}'`.
3. **The alert's first check in the cluster** (step 4.6's tests): creating a token Secret in a scratch namespace fires it; that test confirms the controller manager's update is what the alert sees.

## Likely causes

- A tool that still asks for a token Secret (older CI integrations).
- An attacker keeping access.

## Fixes

- **Not needed:** delete the Secret, which revokes the token (risk low, irreversible for that token, command).
- **Needed by a tool:** give it a short-lived token instead (`kubectl create token`, or a projected volume).
- **Unexplained:** delete it, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2 unless something shows data was taken or changed (SEV1), when the identity is unknown, the action was not planned, or the person named denies it. Preserve the evidence first: the audit archive keeps the raw events for a year (`rl-org-k8s-audit-<suffix>` in Log Archive).

## Related

The audit log in Grafana's organization **Security**; the audit archive in Log Archive; [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md).
