# Runbook: KubeBreakGlassAdminUsed

- **Alert:** `KubeBreakGlassAdminUsed`
- **Severity:** critical
- **Components:** the API server's audit log, Loki's ruler (tenant `security`), the break-glass kubeconfig
- **Related decisions:** [ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/); [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/); the [step 4.7 spec](https://docs.russetleaf.dev/specs/phase-1/4.7-cluster-access/)

## Summary

The Talos-generated admin kubeconfig, which signs in as the user `admin` in the group `system:masters`, made a request to the API server. From step 4.7, that credential is kept only in Bitwarden (`rl-onprem - break-glass kubeconfig`) and the break-glass kit, and the daily sign-in goes through Dex, so every use of it is break-glass. A client certificate cannot be revoked: a use nobody declared means the cluster's CA may have to be rotated.

## Symptoms

`KubeBreakGlassAdminUsed` in `#rl-security`, `#rl-critical` and `#rl-onprem-alerts`, with the user `admin`.

## Impact

- **During a declared break-glass** (the lost-access runbook, `https://docs.russetleaf.dev/runbooks/lost-access/`): expected. It is acknowledged in the incident thread, and nothing else is done here.
- **Otherwise:** someone holds a credential with full control of the cluster that cannot be revoked: **SEV1**.

## Checks

Queries of the audit log run in Grafana (`https://monitoring.russetleaf.dev`), signed in through Dex as a member of `russetleaf-platform-admin@russetleaf.dev`, which alone reaches the organization **Security**: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**. If sign-in is down, which is the usual reason for break-glass, the same queries run from the workstation once access is back; the audit archive keeps the raw events for a year.

1. **Is a break-glass declared?** Read `#rl-critical` for an open incident thread that says the lost-access runbook is in use, with its start time. If there is one and the times match, acknowledge the alert in that thread and stop here.
2. **What the credential did,** from the first request:

    ```logql
    {job="kube-audit"} |= `"system:masters"` | json | stage!="RequestReceived" | user_username="admin" | line_format "{{.requestReceivedTimestamp}} {{.verb}} {{.objectRef_resource}} {{.objectRef_namespace}}/{{.objectRef_name}} {{.userAgent}} {{.sourceIPs}}"
    ```

    Note the source addresses (`sourceIPs`): the workstation over WireGuard is in `10.10.99.0/24`, the server network in `10.10.0.0/24`. Any other address, or a user agent that is not `kubectl`, is reported.
3. **Changes it made:** the same query with `| verb=~"create|update|patch|delete|deletecollection"`; RBAC changes carry their body (`requestObject`).

## Likely causes

- A break-glass under the lost-access runbook whose incident thread was not opened first.
- A test: the step 4.7 acceptance tests and the runbook's rehearsals use the credential on purpose.
- A tool on the workstation still pointed at an old copy of the admin kubeconfig.
- A leaked copy of the credential (the break-glass kit, a backup, a screen share).

## Fixes

- **A break-glass or a test without a thread:** open the thread now, record what was done and why, and acknowledge the alert there (risk none, command).
- **A tool using an old copy:** find it by its user agent and source address, remove the copy, and point the tool at the daily kubeconfig (risk low, reversible, command).
- **Unexplained:** declare a SEV1, preserve the evidence, then follow the CA rotation runbook (step 7.2, `docs/runbooks/rotate-cluster-ca.md`, planned), which replaces every client certificate of the cluster; until then, a cluster-admin certificate stays valid (risk high, irreversible, command).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)) at SEV1 for any use with no declared break-glass, test or rehearsal behind it. Also check the break-glass kit (`https://docs.russetleaf.dev/runbooks/break-glass-kit-compromise/`) if the copy used may have come from it.

## Related

The lost-access runbook (`https://docs.russetleaf.dev/runbooks/lost-access/`); [`KubeRBACChangedOutsideArgoCD.md`](KubeRBACChangedOutsideArgoCD.md), which the same credential's RBAC changes also fire; the audit log in Grafana's organization **Security**; the audit archive in Log Archive.
