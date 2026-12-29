# Runbook: LokiIngestionErrors

- **Alert:** `LokiIngestionErrors`
- **Severity:** warning
- **Components:** Loki (`logging`), its gateway `logging-loki-gateway` (`logging`), Alloy (`logging-host`), the logs bucket `rl-onprem-logs-<suffix>`
- **Related decisions:** [ADR 1005](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1005-loki-alloy-for-logs/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/)

## Summary

Logs are not reaching Loki: Alloy's pushes fail or are dropped, or Prometheus cannot scrape Loki at all (Loki stopped). Alloy retries, so short failures lose nothing; once its retries run out, it drops lines.

## Symptoms

`LokiIngestionErrors` in `#rl-onprem-alerts`; Grafana's Loki queries fail or show nothing recent; `KubeAuditLogMissing` follows after 15 minutes.

## Impact

Logs and the audit alerts delayed, and lost if it lasts beyond Alloy's retries. The audit archive is separate and unaffected. **SEV3**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **Loki's pod:** `kubectl -n logging get pods -o wide`: `logging-loki-0` `2/2` `Running` on `rl-onprem-cp03`. Restarts with `OOMKilled` (`kubectl -n logging describe pod logging-loki-0 | grep -A3 'Last State'`) mean its memory limit; see [improvement I1-39](https://docs.russetleaf.dev/phase-1-russetleaf-dev/improvements/).
2. **Loki's log:**

    ```bash
    kubectl -n logging logs logging-loki-0 -c loki --tail=100 | grep -E 'level=(error|warn)'
    ```

    `AccessDenied` or `InvalidAccessKeyId` from S3: its key (the Secret `logging-loki-s3`); `rate limit` or `ingestion rate`: Loki's limits.
3. **Alloy's side:**

    ```bash
    kubectl -n logging-host logs daemonset/logging-host-alloy -c alloy --all-pods=true --tail=100 | grep -iE 'loki.write|error'
    ```

    `401` means the gateway refused Alloy's password (step 4); `502` or `504`, that the gateway could not reach Loki (step 1).
4. **The gateway** (Alloy and Grafana reach Loki only through it, with Basic Auth per tenant; step 6.3, decision 7B):

    ```bash
    kubectl -n logging get pods -l app.kubernetes.io/component=gateway -o wide
    kubectl -n logging logs deployment/logging-loki-gateway --tail=100 | grep -E '\] +(401|5[0-9][0-9]) "'
    kubectl -n logging get externalsecret logging-loki-gateway-htpasswd
    kubectl -n logging-host get externalsecret logging-alloy-loki-gateway
    ```

    Expected: the gateway's pod `1/1` `Running`; no lines with `401` or a `5xx` status; both ExternalSecrets `SecretSynced`, `True`.

## Likely causes

- Loki restarting for lack of memory (the audit log's volume, decision 10 of the spec).
- Loki's S3 key refused (rotated or revoked), so it cannot flush.
- Loki's ingestion limits exceeded by a noisy workload.
- The gateway down, or its users file and Alloy's passwords out of step after a rotation (one of the two Secrets not yet refreshed, or the gateway or Alloy not restarted).

## Fixes

- **Out of memory** (risk low, reversible, Git): apply option A of the decision log's 2026-12-26 row (the trimmed audit policy), or raise `singleBinary.resources.limits.memory` in `platform/logging/overlays/onprem/values.yaml`.
- **The key refused** (risk low, reversible, command): if the key was replaced or revoked, follow the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/#lokis-and-the-audit-archives-keys). If the Secrets Manager entry `rl/onprem/logging/loki-access-key` already holds a working key, have External Secrets read it again and restart Loki, which reads its credentials file only when it starts:

    ```bash
    kubectl -n logging annotate externalsecret logging-loki-s3 force-sync="$(date +%s)" --overwrite
    kubectl -n logging rollout restart statefulset/logging-loki
    kubectl -n logging rollout status statefulset/logging-loki --timeout=300s
    kubectl -n logging logs logging-loki-0 -c loki --since=5m | grep -cE 'AccessDenied|InvalidAccessKeyId'
    ```

    Expected: `annotated`, `restarted`, `statefulset rolling update complete`, then `0`.
- **The gateway refuses Alloy or Grafana** (risk low, reversible, command), for example after a rotation: have External Secrets read the three entries again, then restart the gateway, Alloy and Grafana, so every side holds the passwords now in Secrets Manager (Grafana reads its `apps` password from `envValueFrom` only when it starts):

    ```bash
    kubectl -n logging annotate externalsecret logging-loki-gateway-htpasswd force-sync="$(date +%s)" --overwrite
    kubectl -n logging-host annotate externalsecret logging-alloy-loki-gateway force-sync="$(date +%s)" --overwrite
    kubectl -n monitoring annotate externalsecret logging-grafana-loki-gateway force-sync="$(date +%s)" --overwrite
    kubectl -n logging rollout restart deployment/logging-loki-gateway
    kubectl -n logging-host rollout restart daemonset/logging-host-alloy
    kubectl -n monitoring rollout restart deployment/monitoring-grafana
    kubectl -n logging rollout status deployment/logging-loki-gateway --timeout=180s
    kubectl -n logging-host rollout status daemonset/logging-host-alloy --timeout=300s
    kubectl -n monitoring rollout status deployment/monitoring-grafana --timeout=180s
    kubectl -n logging logs deployment/logging-loki-gateway --since=2m | grep -cE '\] +401 "'
    ```

    Expected: `annotated` three times, `restarted` three times, the three rollouts complete, then `0`.

    The organization **Security**'s data source **Loki** holds the `security` password typed in by hand, not from Secrets Manager, so after a rotation enter the new one there too. The click path follows Grafana's documentation: "Click **Connections** in the left-side menu. Click **Data sources**. Select the data source" ([Data source management](https://grafana.com/docs/grafana/latest/administration/data-source-management/)); "**Basic authentication** … Enter the user name and password for your Loki server", and "Click **Save & test** at the bottom of the settings. … When the test succeeds, Grafana displays a success message confirming the data source is working" ([Configure the Loki data source](https://grafana.com/docs/grafana/latest/datasources/loki/configure/)). Grafana's documentation does not describe how a saved password is replaced; Grafana's source (`SecretInput` in `@grafana/ui`) shows a saved password as a disabled field reading `configured`, with a **Reset** button beside it that empties the field.

    1. **Put the `security` password on the clipboard,** in the operator's own terminal. The profile `rl-onprem-admin` is russetleaf-onprem with the `admin` permission set, which may read the Secrets Manager entry `rl/onprem/logging/loki-gateway-credentials`. First check the AWS sign-in:

        ```bash
        aws sts get-caller-identity --profile rl-onprem-admin
        ```

        Expected: JSON whose `"Arn"` ends `assumed-role/AWSReservedSSO_admin_<suffix>/<user>`. If it fails with an expired or missing token, sign in, in a block of its own, since it opens the browser:

        ```bash
        aws sso login --sso-session russetleaf
        ```

        The AWS access portal, `https://russetleaf.awsapps.com/start`, asks, in the order it shows them, for the IAM Identity Center user's name and its password, both in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a touch of a YubiKey, its MFA device. Then, if it appears, an approval screen for a client whose name begins with `botocore-client-` (AWS's documentation does not name its buttons): select the button that allows the access, not the one that denies it. Expected: the terminal prints `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`. Then:

        ```bash
        aws secretsmanager get-secret-value --profile rl-onprem-admin --region us-east-1 \
          --secret-id rl/onprem/logging/loki-gateway-credentials --query SecretString --output text \
          | jq -j '.security // empty' | wl-copy -n >/dev/null 2>&1
        [ -n "$(wl-paste -n)" ] && echo "Password on the clipboard" || echo "Password NOT on the clipboard"
        ```

        Expected: `Password on the clipboard`; the value is never shown.

    2. **Open the data source:** in Grafana (`https://monitoring.russetleaf.dev`), signed in as a server administrator (through Cloudflare Access, with its Google login method or the one-time PIN, then the admin account until step 4.7, user `admin` and the password from the Bitwarden item `rl-onprem - Grafana admin login`; from step 4.7 on, a member of the platform-admin group through Google sign-in), switch to the organization **Security** if it is not the current one (the user icon in the top right corner > **Switch organization** > **Switch to** next to **Security**); then **Connections** (left-side menu) > **Data sources** > **Loki**.

        Expected: the data source's **Settings** tab, with **Connection** > **URL** `http://logging-loki-gateway.logging.svc`, and under **Authentication** the method **Basic authentication**, **User** `security` and **Password** showing `configured`.

    3. **Replace the password:** under **Authentication**, select **Reset** beside **Password**; paste the clipboard into the empty **Password** field; leave **User** `security` and every other setting as they are; select **Save & test** at the bottom of the settings.

        Expected: a green success message confirming the data source is working (its exact text is checked on the screen), and **Password** showing `configured` again. A `401` or authentication error means the pasted value is not the current one: repeat steps 1 and 3.

    4. **Clear the clipboard:**

        ```bash
        wl-copy --clear
        ```

        Expected: no output.

    5. **Check it:** **Explore**, organization **Security**, data source **Loki**, query `{job="kube-audit"}` over the last 15 minutes.

        Expected: audit events from after the rotation.
- **A noisy workload** (risk low, reversible, Git): drop its lines in Alloy (`stage.drop` in `platform/logging-host/overlays/onprem/values.yaml`).

## Escalation

Down for over an hour: the audit alerts are blind; say so in `#rl-security`.

## Related

[`KubeAuditLogMissing.md`](KubeAuditLogMissing.md); Loki's metrics in Prometheus (`loki_ingester_*`), Alloy's (`loki_write_*`).
