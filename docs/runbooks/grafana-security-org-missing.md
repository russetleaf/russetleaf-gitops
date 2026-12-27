# Runbook: grafana-security-org-missing

- **Alert:** none: a runbook for a situation, not an alert
- **Severity:** warning
- **Components:** Grafana (`monitoring`), its volume `monitoring-grafana`, Loki's tenant `security`
- **Related decisions:** [ADR 1035](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1035-platform-security/) (the tenant `security`), spec 4.6 decision 2 as changed on 2026-12-27 (Grafana's database on a volume)

## Summary

Grafana keeps its organizations in its own database (SQLite) on the volume `monitoring-grafana`. The organization **Security** and its data source **Loki** are created once by hand, since Grafana cannot provision organizations and a provisioned data source in a missing organization stops Grafana from starting. If the volume is lost or replaced, the organization and its data source are gone and are created again as below.

## Symptoms

The organization switcher at the top of Grafana's menu shows only **Main Org.**; the audit-log runbooks' queries (Explore, organization **Security**, data source **Loki**) cannot be run.

## Impact

The audit log cannot be searched in Grafana; it is still collected in Loki's tenant `security` and archived in Log Archive, so nothing is lost. SEV3 in [`incident-response.md`](incident-response.md), unless an incident needs the audit log at that moment.

## Checks

1. The volume and the pod, from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig:

    ```bash
    kubectl -n monitoring get pvc monitoring-grafana
    kubectl -n monitoring get pods -l app.kubernetes.io/name=grafana -o wide
    ```

    **Expected:** the claim `Bound`; the pod `Running` on `rl-onprem-cp03`. A claim younger than Grafana's history (its `AGE`) means the volume was replaced.

2. In Grafana (`https://monitoring.russetleaf.dev`), signed in as a server administrator (the admin account until step 4.7, then a member of the platform-admin group through Google): **Administration** > **General** > **Organizations**.

    **Expected:** the list shows **Security**. If it does, the problem is elsewhere: check the data source in step 3 of the fixes.

## Likely causes

- The volume was lost with `rl-onprem-cp03`'s disk, or deleted and recreated.
- Grafana was reinstalled with a new claim.

## Fixes

Each fix is a **command** in Grafana's UI, low risk and reversible (the organization can be deleted again); record it in the incident thread.

1. **Create the organization:** **Administration** > **General** > **Organizations** > **New org**; **Org. name** `Security`; **Create**.
    **Expected:** Grafana opens the new organization's settings, named **Security**.
2. **Switch to it:** the organization switcher at the top of the menu > **Security**.
3. **Create the data source:** **Connections** > **Data sources** > **Add new data source** > **Loki**; then:
    - **Name** `Loki`;
    - **Connection** > **URL** `http://logging-loki.logging.svc:3100`;
    - **HTTP headers** > **Add header**: **Header** `X-Scope-OrgID`, **Value** `security`;
    - **Save & test**.

    **Expected:** "Data source successfully connected." Nothing refers to the data source's UID, so the one Grafana assigns is kept.

4. **Check it:** **Explore**, organization **Security**, data source **Loki**, query `{job="kube-audit"}` over the last hour.
    **Expected:** audit events.

## Escalation

If the volume cannot be bound (the node or its disk is down), follow the node's recovery first; Grafana's main organization still works once the pod runs.

## Related

The audit-log runbooks (for example [`KubeExecIntoProdPod.md`](KubeExecIntoProdPod.md)); [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md).
