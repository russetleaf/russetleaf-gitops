# Runbook: KubeUnexpectedSecretRead

- **Alert:** `KubeUnexpectedSecretRead`
- **Severity:** warning
- **Components:** the API server's audit log, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1034](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1034-kubernetes-threat-model-coverage/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/)

## Summary

A Secret was read (`get`, `list` or `watch`) by an identity that is not on the alert's expected list: the system's own identities and the controllers that read Secrets (`platform/detections/rules/kube-audit/KubeUnexpectedSecretRead.yml`). A person reading a Secret by hand fires it too.

## Symptoms

`KubeUnexpectedSecretRead` in `#rl-security`, naming the user and the namespace.

## Impact

Possible exposure of the Secrets in that namespace: **SEV2** until the read is explained.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Queries of the audit log run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **Which Secrets, by whom, from where:**

    ```logql
    {job="kube-audit"} |= `"resource":"secrets"` | json | stage!="RequestReceived" | user_username="<the user>"
    ```

    `objectRef_name` (empty for a `list`, which returns every Secret in the namespace), `verb`, `sourceIPs` (read from the line itself: `| json` skips arrays), `userAgent`.

## Likely causes

- A new controller or operator that reads Secrets, installed without adding it to the expected list.
- A person running `kubectl get secret` (a runbook's step, or debugging).
- A stolen credential.

## Fixes

- **A legitimate new reader** (risk low, reversible, Git): add its exact service account to the rule's `filter_controllers` list in `platform/detections/rules/kube-audit/KubeUnexpectedSecretRead.yml`, with a line in its `nomatch.log` in `platform/detections/tests/KubeUnexpectedSecretRead/`, and run `tools/build_detections.py` to regenerate the ruler file.
- **A person, planned:** none; note why.
- **Unexplained:** treat every Secret it could read as leaked: rotate them through the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/), revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2 unless something shows data was taken or changed (SEV1), when the identity is unknown, the action was not planned, or the person named denies it. Preserve the evidence first: the audit archive keeps the raw events for a year (`rl-org-k8s-audit-<suffix>` in Log Archive).

## Related

The audit log in Grafana's organization **Security**; the audit archive in Log Archive; [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md).
