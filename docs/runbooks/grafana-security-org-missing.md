# Runbook: grafana-security-org-missing

- **Alert:** none: a runbook for a situation, not an alert
- **Severity:** warning
- **Components:** Grafana (`monitoring`), its volume `monitoring-grafana`, Loki's tenant `security`
- **Related decisions:** [ADR 1035](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1035-platform-security/) (the tenant `security`), spec 4.6 decision 2 as changed on 2026-12-27 (Grafana's database on a volume)

## Summary

Grafana keeps its organizations in its own database (SQLite) on the volume `monitoring-grafana`. The organization **Security** and its data source **Loki** are created once by hand, since Grafana cannot provision organizations and a provisioned data source in a missing organization stops Grafana from starting. If the volume is lost or replaced, the organization and its data source are gone and are created again as below.

## Symptoms

**Administration** > **General** > **Organizations** lists only **Main Org.**; the audit-log runbooks' queries (Explore, organization **Security**, data source **Loki**) cannot be run.

## Impact

The audit log cannot be searched in Grafana; it is still collected in Loki's tenant `security` and archived in Log Archive, so nothing is lost. SEV3 in [`incident-response.md`](incident-response.md), unless an incident needs the audit log at that moment.

## Checks

1. The volume and the pod, from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig:

    ```bash
    kubectl -n monitoring get pvc monitoring-grafana
    kubectl -n monitoring get pods -l app.kubernetes.io/name=grafana -o wide
    ```

    **Expected:** the claim `Bound`; the pod `Running` on `rl-onprem-cp03`. A claim younger than Grafana's history (its `AGE`) means the volume was replaced.

2. In Grafana (`https://monitoring.russetleaf.dev`), signed in as a server administrator (through Cloudflare Access, with its Google login method or the one-time PIN, then the admin account until step 4.7; from step 4.7 on, a member of the platform-admin group through Google sign-in): **Administration** > **General** > **Organizations**.

    **Expected:** the list shows **Security**. If it does, the problem is elsewhere: check the data source in step 3 of the fixes.

## Likely causes

- The volume was lost with `rl-onprem-cp03`'s disk, or deleted and recreated.
- Grafana was reinstalled with a new claim.

## Fixes

Each fix is a **command** in Grafana's UI, low risk and reversible (the organization can be deleted again); record it in the incident thread.

1. **Create the organization:** **Administration** > **General** > **Organizations** > **+ New org**; enter the name `Security`; **Create**.

    **Expected:** Grafana creates the organization and opens its **Default preferences** page; it may already have switched into **Security**.

2. **Switch to it** (if Grafana has not already): the user icon in the top right corner > **Switch organization** > **Switch to** next to **Security**.

    **Expected:** the top of the menu or the profile shows **Security** as the current organization.

3. **Create the data source:** **Connections** > **Add new connection**; type `Loki` in the search bar; select **Loki**; **Add new data source** (upper right); then:
    - **Name** `Loki`;
    - **Connection** > **URL** `http://logging-loki.logging.svc:3100`;
    - **Authentication** > **Custom HTTP headers**: **Header** `X-Scope-OrgID`, **Value** `security`;
    - **Save & test**.

    **Expected:** a green success message confirming the data source works (its exact text is checked on the screen). Nothing refers to the data source's UID, so the one Grafana assigns is kept.

4. **From step 4.7 on, restart Grafana:** its `org_mapping` reads the organizations when Grafana starts, so the platform-admin group's mapping to **Security** applies only after a restart (before step 4.7, skip this step). Restart it through Argo CD's restart action, which the `operator` role may run while it may not patch workloads in Kubernetes (step 4.7, decision 16A). First sign in to Argo CD's server (the server route, never `--core`, which uses the caller's own Kubernetes rights and so is refused to `operator`): `argocd login deploy.russetleaf.dev --sso --grpc-web` opens a browser on `login.russetleaf.dev`, where Cloudflare Access asks for its one-time PIN (sent to the operator's address) and Google then asks for the daily account `<name>@russetleaf.dev`, its password from the Bitwarden item `Google Workspace russetleaf - operator login` and a YubiKey touch; the terminal then prints `'<name>@russetleaf.dev' logged in successfully` (**to be verified:** the CLI's route through Cloudflare Access, the need for `--grpc-web`, the message text, the **Restart** label in the UI and the flags of `argocd app actions run` are not yet checked by the verifier, and are tried in kind before step 4.7 merges). Then run `argocd app actions run monitoring restart --kind Deployment --resource-name monitoring-grafana --namespace monitoring` (or, in `https://deploy.russetleaf.dev`, the Application `monitoring`, the resource `Deployment` `monitoring-grafana`, **Restart** in its actions menu), and wait for the rollout:

    ```bash
    kubectl -n monitoring rollout status deployment/monitoring-grafana --timeout=180s
    ```

    **Expected:** `argocd app actions run` returns without an error and prints nothing else (its output is part of what is to be verified), then `deployment "monitoring-grafana" successfully rolled out`; signed in again, **Administration** > **General** > **Organizations** lists **Security** with ID `2` (if Grafana gave it another ID, step 4.7's `org_mapping` must be changed to match).

5. **Check it:** **Explore**, organization **Security**, data source **Loki**, query `{job="kube-audit"}` over the last hour.

    **Expected:** audit events.

## Escalation

If the volume cannot be bound (the node or its disk is down), follow the node's recovery first; Grafana's main organization still works once the pod runs.

## Related

The audit-log runbooks (for example [`KubeExecIntoProdPod.md`](KubeExecIntoProdPod.md)); [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md).
