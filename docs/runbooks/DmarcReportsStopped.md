# Runbook: DmarcReportsStopped

- **Alert:** `DmarcReportsStopped`
- **Severity:** warning
- **Components:** the DMARC record, the `dmarc-reports` group, the reports mailbox `russetleaf-dmarc-reports@russetleaf.dev`, its OAuth refresh token, parsedmarc (`dmarc`), Loki
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.16 spec](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/)

## Summary

No DMARC aggregate report record has reached Loki's tenant `security` for three days. Receivers send reports daily for a domain that sends mail, so the chain from the DMARC record to Loki is broken somewhere, and `DmarcSpoofedSender` and `DmarcNewSource` see nothing meanwhile. It also fires from parsedmarc's first start until the first report arrives.

## Symptoms

`DmarcReportsStopped` in `#rl-security`; the pod `parsedmarc` restarting or not ready.

## Impact

No alerts on mail sent as the domain until it is fixed. Reports wait in the mailbox, so nothing is lost: parsedmarc reads them once it runs again. **SEV3**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. They change nothing.

1. **The pod:**

    ```bash
    kubectl -n dmarc get pods -l app.kubernetes.io/name=parsedmarc
    kubectl -n dmarc logs deployment/parsedmarc --tail=100
    ```

    `1/1` `Running` with no errors means parsedmarc runs and the reports are missing upstream (step 3). `invalid_grant` in the log means the refresh token was revoked or expired, or the reports mailbox's password changed (step 2). `Please visit this URL` means the same: the refresh failed and `mailsuite` fell back to a browser flow.
2. **The token's Secret:** `kubectl -n dmarc get externalsecret parsedmarc-gmail-token`: `SecretSynced` and `True`.
3. **The mail:** signed in to Gmail as `russetleaf-dmarc-reports@russetleaf.dev` in a private window (the reports mailbox's password and a security key), check that reports arrive in the inbox or under the label `parsedmarc-processed` within the last three days. None: check the `_dmarc` TXT record (`dig +short TXT _dmarc.russetleaf.dev`, which shows `rua=mailto:` with the `dmarc-reports` group), and that the reports mailbox is still a member of `dmarc-reports` (Admin console, **Menu → Directory → Groups** → `dmarc-reports` → **Members**).
4. **Loki:** `kubectl -n logging get pods`: `logging-loki-0` `2/2` `Running`.

## Likely causes

- The refresh token revoked or expired: the reports mailbox's password was changed ("The user changed passwords and the refresh token contains Gmail scopes"), its access was revoked, or the token went unused for six months.
- The reports mailbox removed from `dmarc-reports`, or the DMARC record changed.
- Loki down (`LokiIngestionErrors` too).

## Fixes

- **The token** (risk low, reversible, a command outside Git): a new consent and the new token into both Secrets Manager entries, by the [DMARC reports OAuth client setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/dmarc-reports-oauth-client/); then `kubectl -n dmarc annotate externalsecret parsedmarc-gmail-token force-sync="$(date +%s)" --overwrite` and `kubectl -n dmarc rollout restart deployment/parsedmarc`.
- **The group or the record:** restore the membership in the Admin console, or the `_dmarc` record in `envs/onprem` (`russetleaf-infra`) by pull request.
- **Loki:** follow [`LokiIngestionErrors.md`](LokiIngestionErrors.md).

## Escalation

A token revoked by no one the operator knows of: treat it as a sign the reports mailbox was tampered with, and follow [`WorkspaceSuspiciousSignIn.md`](WorkspaceSuspiciousSignIn.md) for that account.

## Related

[`DmarcSpoofedSender.md`](DmarcSpoofedSender.md); `platform/dmarc/README.md`.
