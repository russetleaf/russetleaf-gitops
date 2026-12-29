# Runbook: grafana-security-org-missing

- **Alert:** none: a runbook for a situation, not an alert
- **Severity:** warning
- **Components:** Grafana (`monitoring`), its volume `monitoring-grafana`, Loki's tenant `security` and its gateway `logging-loki-gateway`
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

2. In Grafana (`https://monitoring.russetleaf.dev`), signed in as a server administrator (through Cloudflare Access, with its Google login method or the one-time PIN, then the admin account until step 4.7, user `admin` and the password from the Bitwarden item `rl-onprem - Grafana admin login`; from step 4.7 on, a member of the platform-admin group through Google sign-in): **Administration** > **General** > **Organizations**.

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

3. **Put the gateway's password for the tenant `security` on the clipboard,** in the operator's own terminal. The Loki gateway takes the tenant from the Basic Auth user (step 6.3, decision 7B), and the password is in the Secrets Manager entry `rl/onprem/logging/loki-gateway-credentials`, key `security`. The profile `rl-onprem-admin` is russetleaf-onprem with the `admin` permission set, which may read the entry: it is encrypted with the AWS managed key `aws/secretsmanager`, which any principal of the account allowed `secretsmanager:GetSecretValue` can use through Secrets Manager, so no key policy names it. First check the AWS sign-in:

    ```bash
    aws sts get-caller-identity --profile rl-onprem-admin
    ```

    **Expected:** JSON whose `"Arn"` ends `assumed-role/AWSReservedSSO_admin_<suffix>/<user>`. If it fails with an expired or missing token, sign in, in a block of its own, since it opens the browser:

    ```bash
    aws sso login --sso-session russetleaf
    ```

    The AWS access portal, `https://russetleaf.awsapps.com/start`, asks, in the order it shows them, for the IAM Identity Center user's name and its password, both in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a touch of a YubiKey, its MFA device. Then, if it appears, an approval screen for a client whose name begins with `botocore-client-` (AWS's documentation does not name its buttons): select the button that allows the access, not the one that denies it.

    **Expected:** the terminal prints `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`. Then:

    ```bash
    aws secretsmanager get-secret-value --profile rl-onprem-admin --region us-east-1 \
      --secret-id rl/onprem/logging/loki-gateway-credentials --query SecretString --output text \
      | jq -j '.security // empty' | wl-copy -n >/dev/null 2>&1
    [ -n "$(wl-paste -n)" ] && echo "Password on the clipboard" || echo "Password NOT on the clipboard"
    ```

    **Expected:** `Password on the clipboard`; the value is never shown.

4. **Create the data source:** **Connections** > **Add new connection**; type `Loki` in the search bar; select **Loki**; **Add new data source** (upper right; Grafana 12.3 and earlier label it **Create a Loki data source**); then:
    - **Name** `Loki`;
    - **Connection** > **URL** `http://logging-loki-gateway.logging.svc`;
    - **Authentication** > **Authentication methods** > **Authentication method**: **Basic authentication**; **User** `security`; **Password**: paste from the clipboard;
    - no custom HTTP headers (the gateway sets `X-Scope-OrgID` from the user and replaces any header sent);
    - **Save & test**.

    **Expected:** a green success message confirming the data source works (its exact text is checked on the screen). Nothing refers to the data source's UID, so the one Grafana assigns is kept. Then clear the clipboard:

    ```bash
    wl-copy --clear
    ```

    **Expected:** no output.

5. **From step 4.7 on, restart Grafana:** its `org_mapping` reads the organizations when Grafana starts, so the platform-admin group's mapping to **Security** applies only after a restart (before step 4.7, skip this step):

    ```bash
    kubectl -n monitoring rollout restart deployment/monitoring-grafana
    kubectl -n monitoring rollout status deployment/monitoring-grafana --timeout=180s
    ```

    **Expected:** `deployment.apps/monitoring-grafana restarted`, then `deployment "monitoring-grafana" successfully rolled out`; signed in again, **Administration** > **General** > **Organizations** lists **Security** with ID `2` (if Grafana gave it another ID, step 4.7's `org_mapping` must be changed to match).

6. **Check it:** **Explore**, organization **Security**, data source **Loki**, query `{job="kube-audit"}` over the last hour.

    **Expected:** audit events.

## Escalation

If the volume cannot be bound (the node or its disk is down), follow the node's recovery first; Grafana's main organization still works once the pod runs.

## Related

The audit-log runbooks (for example [`KubeExecIntoProdPod.md`](KubeExecIntoProdPod.md)); [`KubeAuditLogMissing.md`](KubeAuditLogMissing.md).
