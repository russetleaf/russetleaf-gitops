# Runbook: KubeAdmissionWebhookChanged

- **Alert:** `KubeAdmissionWebhookChanged`
- **Severity:** warning
- **Components:** the API server's audit log, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1034](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1034-kubernetes-threat-model-coverage/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/)

## Summary

A ValidatingWebhookConfiguration or MutatingWebhookConfiguration was created, changed or deleted by an identity other than Argo CD and the components that inject their own CA bundles (cert-manager's CA injector, External Secrets' certificate controller, the Prometheus Operator's admission job).

## Symptoms

`KubeAdmissionWebhookChanged` in `#rl-security`, naming the user and the webhook.

## Impact

A webhook sees, or can change, every object it matches: a rogue one can steal Secrets or inject containers; a deleted one turns off a policy. **SEV2**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Queries of the audit log run in Grafana (`https://monitoring.russetleaf.dev`), signed in through Dex as a member of `russetleaf-platform-admin@russetleaf.dev`, which alone reaches the organization **Security** (from step 4.7): **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change:**

    ```logql
    {job="kube-audit"} |~ `"resource":"(validating|mutating)webhookconfigurations"` | json | stage!="RequestReceived" | user_username="<the user>"
    ```

    `verb`, `objectRef_name`, `sourceIPs` (read from the line itself: `| json` skips arrays), `userAgent`.
2. **The webhook now:** `kubectl get validatingwebhookconfiguration,mutatingwebhookconfiguration <name> -o yaml`: where its `clientConfig` sends requests, and its `rules`.

## Likely causes

- A chart upgrade whose webhook job or controller is not on the expected list.
- A hand change.
- An attacker installing a webhook.

## Fixes

- **A known component** (risk low, reversible, Git): add its service account to the expected list.
- **A hand change:** let Argo CD restore it (risk low, reversible, command).
- **Unexplained:** delete the webhook if Git does not have it, revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2 unless something shows data was taken or changed (SEV1), when the identity is unknown, the action was not planned, or the person named denies it. Preserve the evidence first: the audit archive keeps the raw events for a year (`rl-org-k8s-audit-<suffix>` in Log Archive).

## Related

The audit log in Grafana's organization **Security**; the audit archive in Log Archive; [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md).
