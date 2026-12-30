# `platform/dmarc`: parsedmarc

parsedmarc reads the DMARC aggregate reports for russetleaf.dev and sends each report record to Loki's tenant `security`, where the detections `DmarcSpoofedSender`, `DmarcNewSource` and `DmarcReportsStopped` alert on them (Phase 1 [step 7.16](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/); [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/)). The Application `dmarc` (wave 3) syncs this folder into the namespace `dmarc` when an operator syncs it: it has no automated sync until the step 7.16 build is approved.

**Pending the operator:** how parsedmarc reaches the mailbox waits on spec 7.16 [decision 5](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/#pending-decision-lower-cost-alternatives-to-the-paid-workspace-licenses-improvement-i1-148) (which accounts keep a paid Workspace license). Its option B moves the reports to a Migadu mailbox read over IMAP, which replaces the Gmail API access below (`[gmail_api]` in `base/parsedmarc.ini`, the Gmail token in `base/externalsecret.yaml`, the Google hosts in `base/networkpolicy.yaml`) with an IMAP password; the Gmail API access stands only until the decision is answered.

## What is here

- `base/deployment.yaml`: the ServiceAccount and the Deployment `parsedmarc`, one replica in watch mode, from the project's own image `ghcr.io/domainaware/parsedmarc` pinned by digest. An init container copies the Gmail token into a writable `emptyDir`, since `mailsuite` (parsedmarc's mail library) writes the refreshed token back; the probes pass once that file holds an access token.
- `base/parsedmarc.ini`: the configuration, a ConfigMap with a hash suffix, so a change restarts the pod. It reads the inbox of `russetleaf-dmarc-reports@russetleaf.dev` through the Gmail API, moves each processed message to the label `parsedmarc-processed` (never deleting it), uses the bundled IP and reverse DNS data with the cluster's DNS for lookups, and pushes to `http://logging-loki.logging.svc:3100` with the tenant `security` and the labels `job=parsedmarc`, `host=rl-onprem`, `report_type` and `domain`.
- `base/externalsecret.yaml`: the Secret `parsedmarc-gmail-token` from `rl/onprem/dmarc/reports-mailbox-token` (the reports mailbox's refresh token and the OAuth client `rl-onprem-dmarc-reports`; decision 3 D), as the two files `mailsuite` reads.
- `base/networkpolicy.yaml`: nothing in; out only the cluster's DNS, `gmail.googleapis.com` and `oauth2.googleapis.com` on 443, and Loki on 3100.

## Checkov baseline entries

The rendered Deployment has two Checkov findings in `.checkov-manifests.baseline`. Each is **pending the operator** under the chart-baseline decision (the [chart baseline deviations spec](https://docs.russetleaf.dev/specs/phase-1/chart-baseline-deviations/)); none is accepted until then. Until then, each entry's requirement, scope and controls are recorded here and in the [statement of applicability](https://docs.russetleaf.dev/security/controls-matrix/), row MI1 (`AGENTS.md`, "Accepted deviations are recorded as controlled"):

| Check | Requirement (why the finding stays) | Used only for | Controls that limit it |
|---|---|---|---|
| `CKV2_K8S_6` "Minimize the admission of pods which lack an associated NetworkPolicy", on the pod | The project's policies are CiliumNetworkPolicies (the Phase 1 design), which Checkov does not count as a NetworkPolicy, so it reports the pod as having none; the chart-baseline decision 1 (network policies) settles this group | Not applicable: the pod has a policy, of a kind Checkov cannot see | `base/networkpolicy.yaml`, default-deny in both directions from the start: nothing in; out only the cluster's DNS, `gmail.googleapis.com` and `oauth2.googleapis.com` on 443 by DNS name, and Loki on 3100. It is also the control that keeps this pod off the Reports API (`admin.googleapis.com`), since its Secret holds the same refresh token as `platform/workspace-audit`'s, granted both scopes. No Service; no service-account token; UID 10001, a read-only root filesystem, every capability dropped, no privilege escalation and the `RuntimeDefault` seccomp profile |
| `CKV_K8S_11` "CPU limits should be set", on the Deployment | [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/) sets no CPU limit by default, since a limit throttles a container even when the node has idle CPU, and parsedmarc protects no named neighbor | Each container's own work, within its CPU request | A CPU request (20m, and 10m on the init container), which weights its share under contention, and a memory limit (512Mi, and 64Mi on the init container) on each container; one replica |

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
