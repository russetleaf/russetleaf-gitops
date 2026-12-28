# Runbook: KubeAnonymousOrForbiddenSpike

- **Alert:** `KubeAnonymousOrForbiddenSpike`
- **Severity:** warning
- **Components:** the API server's audit log, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1034](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1034-kubernetes-threat-model-coverage/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/)

## Summary

More than 20 requests in 5 minutes were anonymous, unauthenticated (401) or forbidden (403), not counting the kubelets' anonymous health checks of `/livez`, `/readyz` and `/healthz`.

## Symptoms

`KubeAnonymousOrForbiddenSpike` in `#rl-security`, naming the user (`system:anonymous` for unauthenticated requests).

## Impact

A probe of the API server from inside the network or a pod, or a component whose credential broke: **SEV3**, **SEV2** if the source is not a known component.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Queries of the audit log run in Grafana (`https://monitoring.russetleaf.dev`), signed in through Dex as a member of `russetleaf-platform-admin@russetleaf.dev`, which alone reaches the organization **Security** (from step 4.7): **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The refused requests:**

    ```logql
    {job="kube-audit"} |~ `"username":"system:anonymous"|"code":40[13]` | json | stage!="RequestReceived" | requestURI!~"/(livez|readyz|healthz).*"
    ```

    `user_username`, `requestURI`, `sourceIPs` (read from the line itself: `| json` skips arrays), `userAgent` and `responseStatus_code`: a component's own user agent and one path repeated is a broken credential; many paths from one address is a scan.

## Likely causes

- A component whose token expired or whose role lost a permission after an upgrade.
- A scan from a compromised pod or a machine on the server network.

## Fixes

- **A broken component** (risk low, reversible, Git): restore the permission it lost, or restart it to renew its token.
- **A scan:** find the pod or machine behind the address (`kubectl get pods -A -o wide | grep <address>`), isolate it, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2 unless something shows data was taken or changed (SEV1), when the identity is unknown, the action was not planned, or the person named denies it. Preserve the evidence first: the audit archive keeps the raw events for a year (`rl-org-k8s-audit-<suffix>` in Log Archive).

## Related

The audit log in Grafana's organization **Security**; the audit archive in Log Archive; [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md).
