# `platform/dmarc`: parsedmarc

parsedmarc reads the DMARC aggregate reports for russetleaf.dev and sends each report record to Loki's tenant `security`, where the detections `DmarcSpoofedSender`, `DmarcNewSource` and `DmarcReportsStopped` alert on them (Phase 1 [step 7.16](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/); [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/)). The Application `dmarc` (wave 3) syncs this folder into the namespace `dmarc`.

## What is here

- `base/deployment.yaml`: the ServiceAccount and the Deployment `parsedmarc`, one replica in watch mode, from the project's own image `ghcr.io/domainaware/parsedmarc` pinned by digest. An init container copies the Gmail token into a writable `emptyDir`, since `mailsuite` (parsedmarc's mail library) writes the refreshed token back; the probes pass once that file holds an access token.
- `base/parsedmarc.ini`: the configuration, a ConfigMap with a hash suffix, so a change restarts the pod. It reads the inbox of `russetleaf-dmarc-reports@russetleaf.dev` through the Gmail API, moves each processed message to the label `parsedmarc-processed` (never deleting it), uses the bundled IP and reverse DNS data with the cluster's DNS for lookups, and pushes to `http://logging-loki.logging.svc:3100` with the tenant `security` and the labels `job=parsedmarc`, `host=rl-onprem`, `report_type` and `domain`.
- `base/externalsecret.yaml`: the Secret `parsedmarc-gmail-token` from `rl/onprem/dmarc/reports-mailbox-token` (the reports mailbox's refresh token and the OAuth client `rl-onprem-dmarc-reports`; decision 3 D), as the two files `mailsuite` reads.
- `base/networkpolicy.yaml`: nothing in; out only the cluster's DNS, `gmail.googleapis.com` and `oauth2.googleapis.com` on 443, and Loki on 3100.

## Before the first sync

The reports mailbox, its OAuth consent and the value of `rl/onprem/dmarc/reports-mailbox-token` come first, by the [DMARC reports OAuth client setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/dmarc-reports-oauth-client/); the Secrets Manager entry itself is created by `envs/onprem` in `russetleaf-infra`. Until the value exists, the ExternalSecret reports `SecretSyncedError` and the pod waits in `Init`.

## After the sync

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`, Expected: `Connection successfully activated`) and the operator's kubeconfig. They change nothing:

```bash
kubectl -n dmarc get externalsecret parsedmarc-gmail-token
kubectl -n dmarc get pods -l app.kubernetes.io/name=parsedmarc
kubectl -n dmarc logs deployment/parsedmarc --tail=50
```

Expected: the ExternalSecret `SecretSynced` and `True`; one pod `1/1` `Running`; and a log without `Gmail API Error` or `invalid_grant`. Within a day, the first reports appear in Grafana (**Explore**, the organization **Security**, data source **Loki**) for `{job="parsedmarc", report_type="aggregate"}`, and `DmarcReportsStopped`, which fires from the first start until then, resolves.
