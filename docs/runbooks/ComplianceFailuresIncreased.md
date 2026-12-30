# Runbook: ComplianceFailuresIncreased

- **Alert:** `ComplianceFailuresIncreased`
- **Severity:** warning, in `#rl-security`
- **Components:** Trivy Operator in `trivy-operator` and its `ClusterComplianceReport` objects `k8s-nsa-1.0`, `k8s-pss-baseline-0.1` and `k8s-pss-restricted-0.1`; the workloads they assess
- **Related decisions:** [ADR 1031](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1031-kubernetes-component-hardening/), [ADR 1035](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1035-platform-security/), [ADR 3001](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3001-kube-bench-eks-only/), the [step 7.2 spec](https://docs.russetleaf.dev/specs/phase-1/7.2-trivy-kubescape-hardening/) (decision 3)

## Summary

One of Trivy Operator's compliance reports (the NSA hardening guidance, or the Pod Security Standards' baseline or restricted profile) has more failing controls than 24 hours earlier: something deployed or changed in the last day breaks a control that held before. The alert's `title` label is the report's title. The CIS benchmark is not here: kube-bench runs it monthly (`platform/kube-bench/`), and its failures are compared with the accepted-findings file instead.

## Symptoms

`ComplianceFailuresIncreased` in `#rl-security`, naming the report by its title and giving its count of failing controls. The Grafana dashboard **Compliance** (`rl-compliance`) shows the step up in **Failing controls over time**. The alert resolves when the count falls back, or after 24 hours, when the earlier count catches up; the dashboard still shows a failure that remains.

## Impact

Nothing is broken: the alert reports a weaker configuration, not an outage. A new failure in the Pod Security restricted report usually means a workload runs with more privilege than the project's standards allow: **SEV3**. A failure that gives a pod host access or cluster-wide rights it did not have, and that no pull request explains, is a possible compromise: **SEV2**, under [`incident-response.md`](incident-response.md).

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The report:** `kubectl get clustercompliancereports -o custom-columns=NAME:.metadata.name,TITLE:.spec.compliance.title,FAIL:.status.summary.failCount`. The row whose title is the alert's names the report (`k8s-nsa-1.0`, `k8s-pss-baseline-0.1` or `k8s-pss-restricted-0.1`); expect its `FAIL` to equal the alert's value.
2. **The failing controls:** `kubectl get clustercompliancereport <name> -o json | jq -r '.status.summaryReport.controlCheck[] | select(.totalFail > 0) | "\(.id) \(.name): \(.totalFail)"'`. Compare with the same list on the Compliance dashboard 24 hours earlier, or with the report's earlier failing controls in the incident thread of the last alert.
3. **The resources behind a control:** the controls map to configuration-audit checks, so the resources are in the configuration audit reports: `kubectl get configauditreports -A -o json | jq -r '.items[] | select(.report.summary.criticalCount + .report.summary.highCount + .report.summary.mediumCount > 0) | "\(.metadata.namespace)/\(.metadata.name)"'`, then `kubectl -n <namespace> get configauditreport <name> -o json | jq '.report.checks[] | select(.success == false) | {checkID, title, messages}'`.
4. **What changed:** the Argo CD sync history of the Application that owns the resource (`argocd app history <application>`) and the pull request that changed it; or `kubectl -n <namespace> get <kind> <name> -o yaml` for a resource with no Argo CD owner.

## Likely causes

- **A new or changed workload** whose chart or manifest drops a security setting (a container running as root, no seccomp profile, a writable root file system, an added capability).
- **A chart upgrade** whose new version changes its defaults; Renovate's pull request shows the values diff.
- **A resource made outside Git** (a debugging pod, a Job started by hand). A test workload made for this alert's acceptance test is expected, and resolves when it is deleted.
- **A new Trivy Operator release** whose specifications add controls or change a check; the count rises with no workload change. Its release notes say so.

## Fixes

- **Restore the setting in Git** (risk low, reversible, Git change): a pull request that sets the dropped value in the component's values or manifest; Argo CD applies it, and the next compliance run (every 6 hours) lowers the count.
- **Delete a resource made outside Git** (risk low, command): `kubectl -n <namespace> delete <kind> <name>`, recorded in the alert's thread.
- **The failure is required** (a component that needs the setting): fixing it is not possible, so the deviation goes to the operator as a decision with the requirement and the controls that limit it, as the statement of applicability's accepted deviations record them ([statement of applicability](https://docs.russetleaf.dev/security/controls-matrix/)); until it is decided, the alert's thread records it.
- **A new Trivy release changed the checks** (risk low): record the change in the alert's thread; nothing to fix in the cluster.

## Escalation

Declare a SEV2 incident if the new failure gives host access or cluster-wide rights that no pull request explains, and preserve evidence before deleting anything (the compromised-container runbook, `docs/runbooks/compromised-container.md`, once written).

## Related

The Grafana dashboard **Compliance** (`rl-compliance`); [`platform/trivy-operator/README.md`](../../platform/trivy-operator/README.md); [`platform/kube-bench/README.md`](../../platform/kube-bench/README.md); [`docs/talos-hardening.md`](../talos-hardening.md).
