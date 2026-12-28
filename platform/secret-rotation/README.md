# `platform/secret-rotation`: the quarterly password rotation

The job that rotates the passwords the cluster generates for itself (Phase 1 [step 4.5](https://docs.russetleaf.dev/specs/phase-1/4.5-database-and-cache/); [ADR 1047](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)): the CronJob `secret-rotation` in `wordpress`, at 07:00 UTC on the first day of January, April, July and October, and by hand as the first response to a leak of any of these passwords. The Application `secret-rotation` (wave 4) syncs this folder.

## What is here

- `base/cronjob.yaml`: the CronJob, one run at a time, never retried, four successful runs kept.
- `base/rbac.yaml`: the ServiceAccount and Role `secret-rotation`. It may read the Secrets `mariadb-wordpress-a`, `mariadb-wordpress-b`, `mariadb-root`, `valkey-users`, `wordpress-db-active` and `wordpress-salts`, change only `mariadb-root` and `wordpress-db-active`, annotate the `ExternalSecret`s `mariadb-wordpress-a`, `mariadb-wordpress-b`, `valkey-users` and `wordpress-salts`, restart the Deployments `valkey` and `wordpress`, and read the `MariaDB` `mariadb`. It can create nothing.
- `base/secret.yaml`: the Secret `wordpress-db-active` (keys `username` and `password`), created empty and filled by the job's first run; Argo CD ignores its data.
- `base/rules/secret-rotation.yaml`: `SecretRotationFailed` (to `#rl-security`), for a failed run or none successful for 100 days, and the notice `SecretRotationSucceeded` (to `#rl-deploys`, through the route `team=deploys` in `platform/monitoring/overlays/onprem/values.yaml`), for an hour after each successful run.
- `image/Dockerfile`: the image `ghcr.io/russetleaf/rl-secret-rotation`, built by `.github/workflows/secret-rotation-image.yml`.
- The script, `scripts/secret-rotation/rotate-secrets.sh`, and its tests, `scripts/secret-rotation/tests/rotate-secrets.bats`, under the [bash script standard](https://docs.russetleaf.dev/standards/bash/).

## What a run does

1. **The WordPress database users,** alternately. The user `wordpress-db-active` does not name gets a new password: the job sets the `force-sync` annotation on its `ExternalSecret`, External Secrets writes a new generated password into its Secret, and MariaDB Operator applies it. The job checks a login with it, switches `wordpress-db-active` to that user, restarts WordPress once it exists, waits until no session of the old user remains, and then gives the old user a new password too. It stops at the first failed check, before the old user's password changes, so a valid login exists at every moment.
2. **Root,** which the backup Job also connects as: a new random 32-character value in `mariadb-root`. MariaDB Operator changes root with `ALTER USER`, reverts a failed change, and restarts the members one at a time; the job waits for the MariaDB to be ready and checks a login. If the new value was not applied, it puts the old one back in the Secret and fails.
3. **Valkey's ACL users:** new passwords through `valkey-users`' `force-sync`, a Valkey restart (its init container loads them), a login as `wordpress`, then a WordPress restart once it exists. Between the two restarts WordPress runs without its cache.
4. **WordPress's keys and salts** (step 5.2, decision 2A), once the `ExternalSecret` `wordpress-salts` exists: new values through its `force-sync`, then a WordPress restart. Every signed-in user is signed out, and every nonce in an open form expires.
5. **The result** is not posted by the job, which holds no Slack token: from kube-state-metrics' Job metrics, Alertmanager posts a notice of each successful run, `SecretRotationSucceeded`, to `#rl-deploys` once, and `SecretRotationFailed` to `#rl-security` for a failed run or none successful for 100 days.

The job never edits the users', Valkey's or WordPress's keys' Secrets itself: External Secrets would regenerate a password whose Secret no longer matches what it wrote. A run is safe to repeat: it always starts from the user `wordpress-db-active` names.

## Before the first sync

**The image.** The workflow `secret-rotation-image` builds the image when a pull request touching `platform/secret-rotation/image/`, `scripts/secret-rotation/` or `scripts/lib/common.sh` merges to `main`, and prints `Pushed ghcr.io/russetleaf/rl-secret-rotation:sha-<7 characters>@sha256:<digest>` in its run's summary. Until then, `base/cronjob.yaml` names a digest of zeros, and a run cannot start.

1. After the first build, open the package's page, `https://github.com/orgs/russetleaf/packages/container/package/rl-secret-rotation`, then **Package settings**. GitHub links the package to `russetleaf-gitops` through the image's `org.opencontainers.image.source` label, and "repositories that publish packages using a workflow ... are automatically granted `admin` permission". GitHub's pages differ on the package's visibility: one says a package a workflow creates "inherits the visibility and permissions model of the repository where the workflow is run", another that a connected package "automatically inherits the access permissions (but not the visibility)" and that "when you first publish a package, the default visibility is private". So check, changing nothing:
    - under **Manage Actions access**, `russetleaf-gitops` is listed with the **Admin** role, and no other repository is;
    - the package page shows **Public** or **Private**.

    Expected: the **Admin** role for `russetleaf-gitops` only, and either visibility. If the package shows **Private**, under **Danger Zone** select **Change visibility**, then **Public**, and confirm as the screen asks, so the cluster pulls it without credentials (the Phase 1 design's GHCR rule). GitHub warns that "once you make your package public, you cannot make your package private again", which is intended for this image: it holds no secret. Expected after the change: the package page shows **Public**.
2. On a branch, replace the digest of zeros with the printed digest:

    ```bash
    vim platform/secret-rotation/base/cronjob.yaml
    grep -n 'rl-secret-rotation@sha256' platform/secret-rotation/base/cronjob.yaml
    ```

    Expected: one line, with the digest from the workflow's summary. The change reaches `main` by a pull request.
3. Once that pull request is merged, check the signature of the digest the CronJob names, from this repository's clone on `main`, with cosign from `.mise.toml`:

    ```bash
    d="$(grep -o 'sha256:[0-9a-f]\{64\}' platform/secret-rotation/base/cronjob.yaml)"
    echo "digests found: $(printf '%s\n' "${d}" | grep -c sha256)"
    mise exec aqua:sigstore/cosign@3.1.7 -- cosign verify "ghcr.io/russetleaf/rl-secret-rotation@${d}" \
      --certificate-identity-regexp '^https://github.com/russetleaf/russetleaf-gitops/.github/workflows/secret-rotation-image.yml@refs/heads/main$' \
      --certificate-oidc-issuer https://token.actions.githubusercontent.com >/dev/null && echo verified
    unset d
    ```

    Expected: `digests found: 1`, then `verified`. A count other than 1 means the file holds no digest or several: fix it before going on.

## After the sync

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`, Expected: `Connection successfully activated`) and the operator's kubeconfig. They change nothing:

```bash
kubectl -n wordpress get cronjob secret-rotation
kubectl -n wordpress get secret wordpress-db-active -o json | jq -r '.data // {} | keys | join(" ")'
kubectl -n wordpress auth can-i create secrets --as=system:serviceaccount:wordpress:secret-rotation
kubectl -n wordpress auth can-i patch secret/mariadb-root --as=system:serviceaccount:wordpress:secret-rotation
```

Expected: the CronJob with `SCHEDULE` `0 7 1 1,4,7,10 *` and `SUSPEND` `False`; an empty line before the first run, `password username` after it; `no`; `yes`.

## Running it by hand

The first response to a leak of any of these passwords, and the acceptance test:

```bash
job="secret-rotation-manual-$(date -u +%Y%m%d%H%M)"
kubectl -n wordpress create job --from=cronjob/secret-rotation "${job}"
kubectl -n wordpress logs -f --pod-running-timeout=2m "job/${job}"
```

Expected: `job.batch/secret-rotation-manual-<time> created`, then, once its pod runs (`--pod-running-timeout` waits up to 2 minutes for it), the log's headings `Checking the prerequisites`, `Rotating the MariaDB users wordpress_a and wordpress_b`, `Rotating MariaDB's root password`, `Rotating Valkey's ACL users`, `Rotating WordPress's keys and salts` and `Done`, ending with `Rotated: wordpress users (wordpress_<a or b> now active) root valkey salts` (without `salts` before WordPress is deployed). Within about 3 minutes of its end, `[FIRING] SecretRotationSucceeded` appears in `#rl-deploys`, naming the Job. The job takes a few minutes, most of it the MariaDB members' restart after root's change. If it fails, follow [`SecretRotationFailed.md`](../../docs/runbooks/SecretRotationFailed.md).

## Acceptance test

Shows that a run changes every password while a client with the active credentials keeps connecting, that the next backup succeeds, that Argo CD stays `Synced`, and that a failing run fires `SecretRotationFailed`. It uses the MariaDB client pod from [`platform/mariadb/README.md`](../mariadb/README.md) (apply it as described there). If `wordpress-db-active` is still empty, run the job once by hand first: the first run fills it.

**Check first:**

```bash
kubectl -n wordpress get pod mariadb-client-test
kubectl -n wordpress get secret wordpress-db-active -o jsonpath='{.data.username}' | base64 -d; echo
kubectl -n argocd get applications mariadb valkey secret-rotation
```

Expected: the pod `Running`; `wordpress_a` or `wordpress_b`; the three Applications `Synced` and `Healthy`.

**Fingerprints before,** the first 12 characters of a hash of each password, which show a change without showing a value:

```bash
for s in mariadb-wordpress-a mariadb-wordpress-b mariadb-root; do
  printf '%s %s\n' "${s}" "$(kubectl -n wordpress get secret "${s}" -o jsonpath='{.data.password}' | sha256sum | cut -c1-12)"
done
for k in wordpress exporter admin; do
  printf 'valkey-users/%s %s\n' "${k}" "$(kubectl -n wordpress get secret valkey-users -o jsonpath="{.data.${k}}" | sha256sum | cut -c1-12)"
done
```

Expected: six lines, each a name and 12 hexadecimal characters. Keep them on the screen.

**The connection loop,** in a second terminal: once a second, it reads the active user and password from the API and logs in with them from the client pod; the password goes from the Secret into the client's environment through a pipe:

```bash
while :; do
  u="$(kubectl -n wordpress get secret wordpress-db-active -o jsonpath='{.data.username}' | base64 -d)"
  if kubectl -n wordpress get secret wordpress-db-active -o jsonpath='{.data.password}' | base64 -d \
    | kubectl -n wordpress exec -i mariadb-client-test -- sh -c \
      "MYSQL_PWD=\"\$(cat)\" mariadb -h mariadb-primary.wordpress.svc.cluster.local -u ${u} --ssl --ssl-ca=/etc/russetleaf/internal-ca/ca.crt --connect-timeout=2 -e 'SELECT 1'" >/dev/null 2>&1; then
    printf .
  else
    printf '\n%s failed as %s\n' "$(date -u +%T)" "${u}"
  fi
  sleep 1
done
```

Expected: a line of dots.

**Run the job** in the first terminal, as in "Running it by hand". Expected: as there. Root's change restarts the members one at a time, with a switchover, so the loop may show one or two failed seconds at the switchover, with the active user unchanged at that moment; no failure follows the switch between `wordpress_a` and `wordpress_b`. Record what the loop shows in the spec's outcome, then stop it with Ctrl+C.

**Fingerprints after:** run the two loops above again. Expected: all six fingerprints differ from those before.

**The next backup succeeds** with root's new password:

```bash
job="wordpress-6h-manual-$(date -u +%Y%m%d%H%M)"
kubectl -n wordpress create job --from=cronjob/wordpress-6h "${job}"
kubectl -n wordpress wait "job/${job}" --for=condition=Complete --timeout=600s
```

Expected: `created`, then `condition met`.

**Argo CD stays `Synced`:** `kubectl -n argocd get applications mariadb valkey secret-rotation`. Expected: all three `Synced` and `Healthy`.

**A failing run fires `SecretRotationFailed`:** a run with a missing CA file stops at its first check, before it changes anything:

```bash
kubectl -n wordpress create job --from=cronjob/secret-rotation secret-rotation-fail-test --dry-run=client -o json \
  | jq '.spec.template.spec.containers[0].args += ["--ca-file", "/nonexistent/ca.crt"]' \
  | kubectl -n wordpress create -f -
kubectl -n wordpress wait job/secret-rotation-fail-test --for=condition=Failed --timeout=120s
kubectl -n wordpress logs job/secret-rotation-fail-test | tail -1
```

Expected: `job.batch/secret-rotation-fail-test created`, `condition met`, and `error: cannot read the CA certificate /nonexistent/ca.crt`; within about 7 minutes `[FIRING] SecretRotationFailed` in `#rl-security` (the rule's 5 minutes, its evaluation and Alertmanager's group wait). Then:

```bash
kubectl -n wordpress delete job secret-rotation-fail-test
```

Expected: `deleted`, and `[RESOLVED] SecretRotationFailed` within about 5 minutes.

## References

- The Phase 1 design's ["the rotation job"](https://docs.russetleaf.dev/phase-1-russetleaf-dev/design/#russetleafdev-the-rotation-job) and [ADR 1047](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)
- External Secrets v2.15.0: ["ExternalSecret"](https://external-secrets.io/latest/api/externalsecret/) ("Manual Refresh" with the `force-sync` annotation; `refreshPolicy: OnChange`), checked 2026-12-26
- MariaDB Operator v26.10.2: [security](https://github.com/mariadb-operator/mariadb-operator/blob/v26.10.2/docs/security.md) (root password rotation), checked 2026-12-26
- kube-state-metrics: the Job and CronJob metrics `kube_job_failed`, `kube_job_status_succeeded`, `kube_job_status_completion_time` and `kube_cronjob_created`, checked 2026-12-26
