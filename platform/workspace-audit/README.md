# `platform/workspace-audit`: the Google Workspace audit job

A CronJob copies the Google Workspace login and admin events from the Reports API into Loki's tenant `security` every 15 minutes, where the detections `WorkspaceSuspiciousSignIn`, `WorkspaceNewCountry`, `WorkspaceAdminChange` and `WorkspaceSecondFactorChange` alert on them (Phase 1 [step 7.16](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/); [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/)). The Application `workspace-audit` (wave 3) syncs this folder into the namespace `workspace-audit`.

## What is here

- `base/cronjob.yaml`: the CronJob `workspace-audit`, every 15 minutes, one run at a time, never retried, running `scripts/workspace-audit/workspace_audit.py` in the official Python image (standard library only). A failed run raises `KubeJobFailed` (step 4.4); the next run starts from the same point.
- `base/rbac.yaml`: the ServiceAccount and Role `workspace-audit`, which may only read and replace the ConfigMap `workspace-audit-state`, and that ConfigMap, created empty; Argo CD ignores its data, which the job writes.
- `base/externalsecret.yaml`: the Secret `workspace-audit-token` from `rl/onprem/workspace-audit/reports-mailbox-token`, the same refresh token as `platform/dmarc`'s. The job asks only for `admin.reports.audit.readonly` when it refreshes it.
- `base/networkpolicy.yaml`: nothing in; out only the cluster's DNS, `admin.googleapis.com` and `oauth2.googleapis.com` on 443, the API server, and Loki on 3100.
- The script's ConfigMap comes from `scripts/workspace-audit/kustomization.yaml`; its unit tests are `tools/tests/test_workspace_audit.py`.

## What a run does

1. Reads the end of the last run's window and the events already sent from `workspace-audit-state` (one hour back on the first run).
2. Exchanges the refresh token for an access token for the Reports scope only.
3. Lists the `login` and `admin` activities from 10 minutes before the last window's end until now, since Google says these events arrive in "Near real time (couple of minutes)", and skips those already sent.
4. Pushes one JSON line per event to the stream `{job="workspace-audit", application="<login or admin>"}`, with the fields the detections read (`event_name`, `event_type`, `actor_email`, `ip_address`, `region_code`) and the event's `parameters`.
5. Saves the new state only after Loki accepted every line.

## Before the first sync

The value of `rl/onprem/workspace-audit/reports-mailbox-token` comes from the [DMARC reports OAuth client setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/dmarc-reports-oauth-client/), which also makes the test call to `activities.list` that step 7.16's spec asks for before the reports mailbox's custom Reports role is relied on.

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
