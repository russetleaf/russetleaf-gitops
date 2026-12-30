# `platform/workspace-audit`: the Google Workspace audit job

A CronJob copies the Google Workspace login and admin events from the Reports API into Loki's tenant `security` every 15 minutes, where the detections `WorkspaceSuspiciousSignIn`, `WorkspaceNewCountry`, `WorkspaceAdminChange` and `WorkspaceSecondFactorChange` alert on them (Phase 1 [step 7.16](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/); [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/)). The Application `workspace-audit` (wave 3) syncs this folder into the namespace `workspace-audit` when an operator syncs it: it has no automated sync until the step 7.16 build is approved.

## What is here

- `base/cronjob.yaml`: the CronJob `workspace-audit`, every 15 minutes, one run at a time, never retried, running `scripts/workspace-audit/workspace_audit.py` in the official Python image (standard library only). A failed run raises `KubeJobFailed` (step 4.4); the next run starts from the same point.
- `base/rbac.yaml`: the ServiceAccount and Role `workspace-audit`, which may only read and replace the ConfigMap `workspace-audit-state`, and that ConfigMap, created empty; Argo CD ignores its data, which the job writes.
- `base/externalsecret.yaml`: the Secret `workspace-audit-token` from `rl/onprem/workspace-audit/reports-mailbox-token`, the same refresh token as `platform/dmarc`'s. The job asks only for `admin.reports.audit.readonly` when it refreshes it.
- `base/networkpolicy.yaml`: nothing in; out only the cluster's DNS, `admin.googleapis.com` and `oauth2.googleapis.com` on 443, the API server, and Loki on 3100.
- The script's ConfigMap comes from `scripts/workspace-audit/kustomization.yaml`; its unit tests are `tools/tests/test_workspace_audit.py`.

## Checkov baseline entries

The rendered CronJob has two Checkov findings in `.checkov-manifests.baseline`. Each is **pending the operator** under the chart-baseline decision (the [chart baseline deviations spec](https://docs.russetleaf.dev/specs/phase-1/chart-baseline-deviations/)); none is accepted until then. Until then, each entry's requirement, scope and controls are recorded here and in the [statement of applicability](https://docs.russetleaf.dev/security/controls-matrix/), row MI2 (`AGENTS.md`, "Accepted deviations are recorded as controlled"):

| Check | Requirement (why the finding stays) | Used only for | Controls that limit it |
|---|---|---|---|
| `CKV_K8S_38` "Ensure that Service Account Tokens are only mounted where necessary" | Each run reads the end of the last run's window and the events already sent from the ConfigMap `workspace-audit-state`, and replaces it once Loki has accepted every line ("What a run does", below), through the Kubernetes API with its ServiceAccount's token; the pod spec sets `automountServiceAccountToken: true`, the ServiceAccount itself `false` | The job's container `audit` alone, as the ServiceAccount `workspace-audit`, through the Role `workspace-audit`: `get` and `update` on the ConfigMap `workspace-audit-state` only | `resourceNames` on the Role's one rule (`base/rbac.yaml`); the kubelet's bound, expiring token; the namespace enforces `restricted`; UID 65534, a read-only root filesystem, every capability dropped, no privilege escalation and the `RuntimeDefault` seccomp profile; `base/networkpolicy.yaml` lets the pod reach only the cluster's DNS, `admin.googleapis.com` and `oauth2.googleapis.com` on 443, the API server on 6443 and Loki on 3100; one run at a time (`concurrencyPolicy: Forbid`), each stopped after 600 seconds |
| `CKV_K8S_11` "CPU limits should be set" | [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/) sets no CPU limit by default, since a limit throttles a container even when the node has idle CPU, and the job protects no named neighbor | The container's own work, within its CPU request | A CPU request of 20m, which weights its share under contention, and a memory limit of 256Mi; each run stopped after 600 seconds |

## What a run does

1. Reads the end of the last run's window and the events already sent from `workspace-audit-state` (one hour back on the first run).
2. Exchanges the refresh token for an access token for the Reports scope only.
3. Lists the `login` and `admin` activities from 10 minutes before the last window's end until now, since Google says these events arrive in "Near real time (couple of minutes)", and skips those already sent.
4. Pushes one JSON line per event to the stream `{job="workspace-audit", application="<login or admin>"}`, with the fields the detections read (`event_name`, `event_type`, `actor_email`, `ip_address`, `region_code`) and the event's `parameters`.
5. Saves the new state only after Loki accepted every line.

## Before the first sync

The value of `rl/onprem/workspace-audit/reports-mailbox-token` comes from the [DMARC reports OAuth client setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/dmarc-reports-oauth-client/), which also makes the test call to `activities.list` that step 7.16's spec asks for before the reports mailbox's custom Reports role is relied on.

**PENDING step 7.16 spec decision 5** (which accounts keep a paid Workspace license, improvement I1-148): its option B moves the reports account to Cloud Identity Free, keeping only the custom Reports role and the scope `admin.reports.audit.readonly` for this job. Today the token is the one shared with `platform/dmarc`, which grants both scopes (Gmail and Reports); under option B the token and its setup change. The first sync waits on the answer.

## After the sync

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`, Expected: `Connection successfully activated`) and the operator's kubeconfig. The first starts one run at once rather than waiting for the schedule; the rest change nothing:

```bash
kubectl -n workspace-audit create job --from=cronjob/workspace-audit workspace-audit-first
kubectl -n workspace-audit wait --for=condition=complete job/workspace-audit-first --timeout=300s
kubectl -n workspace-audit logs job/workspace-audit-first
kubectl -n workspace-audit get configmap workspace-audit-state -o json | jq -r '.data["state.json"] | fromjson | .last_end'
kubectl -n workspace-audit delete job workspace-audit-first
```

Expected: `job.batch/workspace-audit-first created`, `condition met`, log lines `application done` for `login` and `admin` and a last line `run done` with no `run failed`; the state's `last_end` within the last few minutes; then `job.batch "workspace-audit-first" deleted`.
