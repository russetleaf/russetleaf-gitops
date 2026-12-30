# `platform/actions-runner-controller`: the self-hosted GitHub Actions runners

ARC (Actions Runner Controller) runs the GitHub Actions jobs that must reach the cluster or the on-premises network on ephemeral runner pods on `rl-onprem-cp02` (Phase 1 [step 5.5](https://docs.russetleaf.dev/specs/phase-1/5.5-self-hosted-runners/); [ADR 1030](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1030-github-actions-ci/), [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/)). The runners serve one repository only: `russetleaf-onprem-jobs`, private, through the runner group `rl-onprem`, which GitHub limits to that repository. The public repositories never run on them; they start those jobs through the dispatch App `russetleaf-dispatch` from their `main` branches (this repository's `.github/workflows/runner-test.yml` is the first).

Two Applications install it, from the charts `gha-runner-scale-set-controller` and `gha-runner-scale-set` 0.15.1 (`ghcr.io/actions/actions-runner-controller-charts`, OCI):

- `actions-runner-controller` (`bootstrap/onprem/actions-runner-controller.yaml`, wave 0): the controller, with `overlays/onprem/values.yaml`, in the namespace `actions-runner-controller`, and the runners' namespace `actions-runner-controller-runners` (`base/namespace.yaml`), where the chart makes the controller's Roles;
- `actions-runner-controller-runners` (`bootstrap/onprem/actions-runner-controller-runners.yaml`, wave 5, after the `ClusterSecretStore` and every other Application, so nothing waits for it): the two scale sets, each a release of `gha-runner-scale-set` with `runners/overlays/onprem/values.yaml` and its own file, and `runners/base/`'s quota and `ExternalSecret`.

## Names pending the operator

The naming standard does not yet cover several names used here, and step 5.5's spec brings each rule to the operator in a decision brief before it goes into the standard. Until those answers, these names are provisional and may change:

- the Helm release names `rl-onprem` and `rl-onprem-staging`, which differ from the standard's "**Helm releases:** the Application's name", because two releases share the Application `actions-runner-controller-runners`;
- the runner group `rl-onprem`;
- the node label value `role=runners`;
- the second Application `actions-runner-controller-runners` from a subdirectory (`runners/`), and its namespace of the same name at the same Pod Security level as the first.

## What is here

- `overlays/onprem/values.yaml`: the controller, named `actions-runner-controller` (its ServiceAccount too), watching only `actions-runner-controller-runners`, so the chart gives it Roles in the two namespaces rather than a ClusterRole; JSON logs; probes; the restricted Pod Security profile; Argo CD's tracking label left off the objects it creates.
- `base/namespace.yaml`: the runners' namespace, at the `restricted` level, opted in to the `ClusterSecretStore` `external-secrets-aws`.
- `runners/overlays/onprem/values.yaml`: what both scale sets share:
    - registered with the organization (`githubConfigUrl: https://github.com/russetleaf`) in the runner group `rl-onprem`, signed in as the GitHub App `russetleaf-runners` from the Secret `actions-runner-controller-github-app`;
    - `minRunners: 0`, `maxRunners: 1`;
    - the controller's ServiceAccount named, since Argo CD's `helm template` cannot look it up;
    - the listener pod within the restricted profile, with requests and a memory limit;
    - the runner pod: no container mode (decision 2A), UID 1001 without privilege escalation (so the image's `sudo` does not work), all capabilities dropped, seccomp `RuntimeDefault`, no ServiceAccount token, `nodeSelector: role: runners`, and a limit of 1.5 CPU and 2 GiB of memory; the image `ghcr.io/actions/actions-runner` by tag and digest.
- `runners/overlays/onprem/rl-onprem.yaml` and `rl-onprem-staging.yaml`: each scale set's name, which is the workflows' `runs-on` value (decision 6A): `rl-onprem` for general jobs, with no cluster role and no tokens, and `rl-onprem-staging` for step 5.6's `staging-test` only, to which step 5.6 adds its staging ServiceAccount and tokens.
- `runners/base/resourcequota.yaml`: `limits.cpu: 1500m` and `limits.memory: 2Gi` in the runners' namespace, so one runner runs at a time across both scale sets.
- `runners/base/externalsecret.yaml`: the Secret `actions-runner-controller-github-app` (keys `github_app_id`, `github_app_installation_id`, `github_app_private_key`) from the Secrets Manager secret `rl/onprem/actions-runner-controller-runners/github-app` (`russetleaf-infra/envs/onprem/secrets.tf`), refreshed hourly.

## Before the first sync

- **The node label:** `rl-onprem-cp02` carries `role=runners`, from Talos's `KubeNodeConfig` in `russetleaf-infra/envs/onprem/locals.tf`. Without it the runner pods stay `Pending`.
- **The App's key in Secrets Manager:** the GitHub organization guide's part for the runners App puts the key from Bitwarden into `rl/onprem/actions-runner-controller-runners/github-app`. Until then the `ExternalSecret` is `SecretSyncedError`, the listeners cannot sign in, and only this Application is `Degraded`.
- **The runner group:** `rl-onprem`, created by hand in the same guide and limited to `russetleaf-onprem-jobs`. A scale set that names a group that does not exist fails to register.

## How a job runs

A job in `russetleaf-onprem-jobs` with `runs-on: rl-onprem` (or `rl-onprem-staging`) is assigned to that scale set; its listener asks the controller for a runner, which starts one pod on `rl-onprem-cp02`; the pod runs that one job and is deleted. A second job waits until the first finishes: the quota refuses a second runner pod, the controller retries it and recreates it after about 10 minutes, and a queued job still runs once the first is done. A job that finds no runner waits, and GitHub fails it after 24 hours.

The tools a job needs are installed by `jdx/mise-action` from the repository's `.mise.toml`; the image has `git`, `curl` and `jq`, but no `kubectl`, `argocd` or OpenTofu.

## Stopping and rolling back

- **A runner slows etcd** (an etcd latency alert while a job runs): set `maxRunners: 0` in `runners/overlays/onprem/values.yaml` in a pull request while it is looked at; queued jobs wait.
- **Rollback:** delete the Application `actions-runner-controller-runners` (its finalizer removes the scale sets, and the controller deregisters them from GitHub); jobs wait and fail after 24 hours rather than falling back to GitHub-hosted runners, which cannot reach the cluster.

## Checks

```bash
kubectl -n actions-runner-controller get pods
kubectl -n actions-runner-controller-runners get autoscalingrunnersets,externalsecrets,resourcequota
kubectl get node rl-onprem-cp02 --show-labels | grep -o 'role=runners'
```

Expected: the controller pod and one listener pod per scale set `Running`; the scale sets `rl-onprem` and `rl-onprem-staging` with `MAXIMUM RUNNERS` 1; the `ExternalSecret` `SecretSynced`; the quota with `limits.cpu: 0/1500m` while no job runs; and `role=runners`.
