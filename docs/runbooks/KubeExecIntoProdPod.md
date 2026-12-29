# Runbook: KubeExecIntoProdPod

- **Alert:** `KubeExecIntoProdPod`
- **Severity:** warning
- **Components:** the API server's audit log, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1034](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1034-kubernetes-threat-model-coverage/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/)

## Summary

Someone opened an interactive session (`exec` or `attach`) into a pod in a namespace that is not a `*-staging` copy. Day-to-day work never needs one; tests that use a client pod (step 4.5's MariaDB and Valkey tests, for example) do, and fire it on purpose.

## Symptoms

`KubeExecIntoProdPod` in `#rl-security`, naming the user and the namespace.

## Impact

A planned test or a recorded break-glass: none. Otherwise a person or a stolen credential has a shell inside a workload: **SEV2** until shown otherwise.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Queries of the audit log run in Grafana (`https://monitoring.russetleaf.dev`), signed in through Dex as a member of `russetleaf-platform-admin@russetleaf.dev`, which alone reaches the organization **Security** (from step 4.7): **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **Who, where and what:**

    ```logql
    {job="kube-audit"} |~ `"subresource":"(exec|attach)"` | json | stage!="RequestReceived"
    ```

    `user_username`, `objectRef_namespace`, `objectRef_name` (the pod), `requestURI` (it holds the command, URL-encoded, after `command=`), `sourceIPs` (read from the line itself: `| json` skips arrays) and `userAgent`.
2. **What else that identity did in the same hour:**

    ```logql
    {job="kube-audit"} | json | user_username="<the user>" | stage!="RequestReceived"
    ```

    Anything beyond the session: Secrets read, objects created or changed.

## Likely causes

- A planned test (a client pod's commands in a README or runbook).
- A person debugging by hand, against the practice of fixing through Git.
- A stolen kubeconfig or service-account token.

## Fixes

- **A planned test:** none; note it in the test's record.
- **Unplanned:** revoke the credential (an Identity Center sign-in: the operator's session; a token: delete its Secret or rotate the service account), delete the pod so its controller starts a clean one (risk low, reversible, command), and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2 unless something shows data was taken or changed (SEV1), when the identity is unknown, the action was not planned, or the person named denies it. Preserve the evidence first: the audit archive keeps the raw events for a year (`rl-org-k8s-audit-<suffix>` in Log Archive).

## Related

The audit log in Grafana's organization **Security**; the audit archive in Log Archive; [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md).
