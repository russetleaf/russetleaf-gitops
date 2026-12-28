# Runbook: KubeRBACChangedOutsideArgoCD

- **Alert:** `KubeRBACChangedOutsideArgoCD`
- **Severity:** warning
- **Components:** the API server's audit log, Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1034](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1034-kubernetes-threat-model-coverage/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/)

## Summary

A Role, ClusterRole, RoleBinding or ClusterRoleBinding was created, changed or deleted by an identity other than Argo CD's application controller and the system's own controllers. Permissions change only through Git.

## Symptoms

`KubeRBACChangedOutsideArgoCD` in `#rl-security`, naming the user, the kind and the object.

## Impact

A possible privilege escalation or persistence: **SEV2**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Queries of the audit log run in Grafana (`https://monitoring.russetleaf.dev`), signed in through Dex as a member of `russetleaf-platform-admin@russetleaf.dev`, which alone reaches the organization **Security** (from step 4.7): **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The change, with its body:**

    ```logql
    {job="kube-audit"} |= `"apiGroup":"rbac.authorization.k8s.io"` | json | stage!="RequestReceived" | verb=~"create|update|patch|delete|deletecollection" | user_username="<the user>"
    ```

    The audit policy logs RBAC changes at the Request level, so `requestObject` holds what was written: the rules or the subjects granted.
2. **Argo CD's view:** the Application owning the object shows **OutOfSync** for it (`argocd app diff <app> --core`), unless the object is not in Git at all.

## Likely causes

- A hand edit during debugging or a test (step 4.6's acceptance test edits a RoleBinding on purpose, and step 4.7's elevation test a ClusterRole, as a member of `russetleaf-platform-admin@russetleaf.dev`).
- An operator or chart that manages its own RBAC, not yet on the expected list.
- An attacker granting themselves access.

## Fixes

- **A hand edit:** let Argo CD restore Git's version (self-heal does it within minutes, or `argocd app sync <app> --core`), or delete an object Git does not have (risk low, reversible, command).
- **A controller that manages RBAC** (risk low, reversible, Git): add its service account to the expected list.
- **Unexplained:** remove the grant first, then revoke the identity, and follow [`incident-response.md`](incident-response.md).

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2 unless something shows data was taken or changed (SEV1), when the identity is unknown, the action was not planned, or the person named denies it. Preserve the evidence first: the audit archive keeps the raw events for a year (`rl-org-k8s-audit-<suffix>` in Log Archive).

## Related

The audit log in Grafana's organization **Security**; the audit archive in Log Archive; [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md).
