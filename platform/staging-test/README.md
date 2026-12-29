# platform/staging-test: what on-demand staging keeps between runs

The pieces of on-demand staging that stay when no test runs (Phase 1 [step 5.6](https://docs.russetleaf.dev/specs/phase-1/5.6-on-demand-staging/); [ADR 1029](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1029-on-demand-staging/)), deployed by the Application `staging-test` (project `platform`, always synced):

- `base/namespace.yaml`: the namespace `wordpress-staging`, `restricted`, `env=staging`, with the labels for External Secrets, the internal CA's bundle and the public Gateway. The staging Applications put their objects in it and take them away; the namespace stays, so `kubectl get all,pvc,mariadb -n wordpress-staging` is empty between runs.
- `base/rbac.yaml`: the ServiceAccount `staging-test-runner` in `actions-runner-controller-runners`, which the `rl-onprem-staging` scale set's runner pods run as, and its Role in `wordpress-staging` only: create and delete the test Jobs, read their pods and logs, wait for the MariaDB's `Restore`, list what is left. Nothing in production.
- `base/externalsecrets.yaml`: the Argo CD account `staging-test`'s token and Slack `russetleaf-bot`'s token, from Secrets Manager (`rl/onprem/actions-runner-controller-runners/argocd-staging-test-token` and `.../slack-bot-token`, JSON with the field `token`, put by hand), for the runner pods only.

## The runner pods

Step 5.5's file `platform/actions-runner-controller/runners/overlays/onprem/rl-onprem-staging.yaml` gives the staging scale set's pods this account and the two tokens. It is not on the branch this folder was built on, so the change is made when both are merged (the step 5.6 spec's build notes): the runner pod's `serviceAccountName: staging-test-runner` with its token mounted (the shared values set `automountServiceAccountToken: false`), and the Secrets `staging-test-argocd-token` and `staging-test-slack-token` mounted read-only at `/run/secrets/staging-test/argocd/` and `/run/secrets/staging-test/slack/`, the paths `scripts/staging-test/staging-test.sh` reads by default.

## Loki

Loki's CiliumNetworkPolicy `logging-loki` (step 4.6) admits only Alloy, Grafana, Prometheus and Loki itself, so the staging runner pods need a rule there (from `actions-runner-controller-runners`, the runner pods' labels, port 3100) for the PHP-error check; made with the merge, as above.
