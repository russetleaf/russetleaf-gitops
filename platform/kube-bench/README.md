# `platform/kube-bench`: the CIS benchmark on each node

kube-bench runs the CIS Kubernetes Benchmark 1.10 on each node of `rl-onprem` once a month and after every upgrade, by Sidero Labs' method for Talos (Phase 1 [step 7.2](https://docs.russetleaf.dev/specs/phase-1/7.2-trivy-kubescape-hardening/); [ADR 3001](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3001-kube-bench-eks-only/)). The Application `kube-bench` (wave 4, the root's highest, since it syncs by hand) applies `overlays/onprem`.

## What is here

- `base/namespace.yaml`: the namespace `kube-bench`, at the `privileged` Pod Security level for enforce, warn and audit, as Sidero Labs' page labels it: the Jobs read the host's processes (`hostPID`) as root, which even `baseline` forbids. Nothing else runs here.
- `base/cronjobs.yaml`: three CronJobs, `kube-bench-rl-onprem-cp01`, `kube-bench-rl-onprem-cp02` and `kube-bench-rl-onprem-cp03`, each pinned to its node with `nodeName`, at 03:00, 04:00 and 05:00 New York time on the first of the month. Each Job runs `kube-bench run --targets master,node --benchmark cis-1.10` with Sidero Labs' two skip lists joined in one `--skip` and `--json`; the image is `docker.io/aquasec/kube-bench` v0.17.0, by digest, from Docker Hub as on Sidero Labs' page. Each container has a memory limit and no CPU limit ([ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/)).

The layout departs from Sidero Labs' page only in running both target sets in one Job per node, since every node here is a control-plane node; the checks run and skipped are the same. The Jobs add hardening the page does not have (no ServiceAccount token, no privilege escalation, every capability dropped, a read-only root file system, the `RuntimeDefault` seccomp profile); the first run on each node is compared with a run of Sidero Labs' own Job to confirm the results are the same.

What the skip list leaves out, and how Talos meets it, is in [`docs/talos-hardening.md`](../../docs/talos-hardening.md).

## Running it by hand

After an upgrade (the upgrade runbook's last step) or to test a change:

```bash
kubectl -n kube-bench create job --from=cronjob/kube-bench-rl-onprem-cp01 kube-bench-rl-onprem-cp01-manual-$(date +%Y%m%d)
kubectl -n kube-bench wait --for=condition=complete --timeout=300s job/kube-bench-rl-onprem-cp01-manual-$(date +%Y%m%d)
kubectl -n kube-bench logs job/kube-bench-rl-onprem-cp01-manual-$(date +%Y%m%d) | jq '.Totals'
```

The same for `rl-onprem-cp02` and `rl-onprem-cp03`. **Expected:** `total_fail` is 0, or every failing check is in the accepted-findings file with a reason; the skipped checks are `INFO`.

## Not yet here

- **The benchmark version** (pending): `--benchmark cis-1.10` is the step 7.2 spec's decision 5, pending the operator (CIS 1.10, or the newer 2.1.0 that meets [ADR 3001](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3001-kube-bench-eks-only/)'s revisit trigger); each CronJob carries a `PENDING` comment, and the version stays 1.10 until the decision is answered.
- **The Kyverno exception** `kube-bench-host-access` (`hostPID: true` and the root user, for the pods of these three CronJobs only): step 6.1's policies are on russetleaf-gitops pull request #48, not merged, which already lists `kube-bench` among the namespaces allowed `privileged`; the exception and `docker.io/aquasec/kube-bench` in the allowed registries are added there, or in this folder once Kyverno is on `main`.
- **The counts in `#rl-security`** with the failures not in the accepted-findings file flagged: the JSON reaches Loki through step 4.6's Alloy; how the counts are posted (a Loki rule, or a step in the Job with the Slack webhook) is built with step 4.6's Loki.
- **The accepted-findings file,** `docs/security/kube-bench-accepted.yaml` (`onprem`), which needs the step 7.2 spec's decision 1 for the CIS manual items, and the first results, `docs/security/kube-bench-onprem-<date>.md`, from the first run.
