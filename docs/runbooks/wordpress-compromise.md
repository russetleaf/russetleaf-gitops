# Runbook: WordPress compromise

- **Alert:** none: a situation (a rogue administrator account, injected content, a defaced page), found by the operator, a visitor, the WPScan run or an audit alert
- **Severity:** SEV1
- **Components:** WordPress (the Deployment `wordpress` in `wordpress`), MariaDB (`mariadb`), Valkey (`valkey`), the Secret `wordpress-salts`, Cloudflare Access on `/wp-admin/*`
- **Related decisions:** [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/) (order of work), [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/) (evidence first), [ADR 1047](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/) (generated secrets), [ADR 1008](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1008-google-sign-in-for-admins/) (no admin password)

> [!WARNING]
> **Draft until rehearsed.** Written on 2026-12-29 in Phase 1 [step 7.14](https://docs.russetleaf.dev/specs/phase-1/7.14-incident-runbooks/), before WordPress (step 5.2) is deployed. The verifier checks its commands before it is followed, and the staging drill of step 7.14 (a rogue admin and an injected post in `wordpress-staging`, with Valkey on) rehearses it. Three pieces it needs are not built yet and are marked **Pending** where they are used: the forensics runbook and evidence bucket (step 7.13), the erasure log's re-apply command (step 5.12) and the personal-data breach runbook (step 5.12).

## Summary

A compromise that lives in WordPress's data rather than its container: an administrator account nobody created, posts or pages with injected content, a defaced page, or a changed option. The response keeps [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/)'s order: preserve the database and the object cache as evidence, remove the attacker's access, end every session by rotating the keys and salts, restore content from before the compromise, flush the object cache, and hand off.

## Symptoms

- An unknown account in **Users** or in `wp user list --role=administrator`.
- Content nobody wrote: spam links, hidden `<script>` or `<iframe>` tags, a changed home page.
- An alert that points at WordPress (`KubeExecIntoProdPod`, a Falco shell alert, a GuardDuty finding on the media bucket), or a report from a visitor.

## Impact

Visitors may be served the attacker's content, and an attacker with an administrator account can install a plugin, which runs code in the pod. Declare **SEV1** ([`incident-response.md`](incident-response.md)). If personal data (commenters' addresses, users' details) may have been read, the breach runbook's 72-hour clock starts when that is found.

## Checks

Commands run from the workstation. This section changes nothing. Post each command and its result in the incident thread. Every `kubectl exec` into a WordPress pod raises `KubeExecIntoProdPod` in `#rl-security`: acknowledge it in the thread as expected.

**1. The tunnel and the sign-in:**

```bash
nmcli connection up rl-onprem-vpn
kubectl config current-context
kubectl auth whoami
```

Expected: `Connection successfully activated`; `rl-onprem`; `oidc:russetleaf-platform-admin@russetleaf.dev` among `Groups`. The first `kubectl` command may open the browser for the Google sign-in: Google asks for the Workspace account's password (from the Bitwarden item `Google Workspace russetleaf - operator login`), then a touch of `yubikey-primary` with its FIDO2 PIN (Bitwarden item `YubiKeys - PINs`). A drill uses the namespace `wordpress-staging` in place of `wordpress` in every command below.

**2. The administrators and recent users:**

```bash
kubectl -n wordpress exec deployment/wordpress -c wordpress -- \
  wp user list --role=administrator --fields=ID,user_login,user_email,user_registered
kubectl -n wordpress exec deployment/wordpress -c wordpress -- \
  wp user list --fields=ID,user_login,roles,user_registered --orderby=registered --order=DESC --number=20
```

Expected: one administrator, `rl-admin` (the naming standard's WordPress user), plus the accounts step 5.8's sign-in created for the operator; any other administrator, or a recent account nobody made, is the attacker's. Record each unknown account's `ID`. The container name `wordpress` is confirmed against step 5.2's chart at the drill.

**3. Recently changed content and plugins:**

```bash
kubectl -n wordpress exec deployment/wordpress -c wordpress -- \
  wp post list --post_type=post,page --orderby=modified --order=DESC --fields=ID,post_title,post_author,post_modified,post_status --posts_per_page=20
kubectl -n wordpress exec deployment/wordpress -c wordpress -- wp plugin list
```

Expected: the posts changed since the last known-good time, with their authors; the plugins the image ships (step 5.1), all `active` as expected. A plugin the image does not ship means code ran in the pod: follow the forensics runbook (`compromised-container.md`, step 7.13; **Pending**) before going further, and treat the incident as a container compromise too.

**4. The time of the compromise:** from the earliest unknown account's `user_registered`, the earliest injected `post_modified`, and the sign-ins in Loki (Grafana, **Explore**, the data source for the tenant `apps`), with this query:

```logql
{namespace="wordpress"} |= "wp-login.php"
```

Post the time, in UTC and New York time, in the thread: the restore below uses a backup taken before it.

## Likely causes

- A stolen session cookie or a vulnerable plugin that let an attacker create an administrator.
- An exploited vulnerability with no fix yet: follow `emergency-vulnerability.md` (step 7.14) to block it first.
- Content injected through the database directly (a leaked database password): hand that credential to the credential leak runbook.

## Fixes

Work in this order, and post in the thread when each stage ends.

**1. Preserve: the database.** Make a directory for the evidence on the workstation, readable only by the operator, apply the MariaDB client pod (`platform/mariadb/tests/client-test.yaml`), and stream a dump of `wordpress` into the directory, with an on-demand backup to the backup bucket beside it:

```bash
evidence="${HOME}/rl-evidence/$(date -u +%Y%m%dT%H%M%SZ)-wordpress"
install -d -m 700 "${evidence}"
echo "${evidence}"
kubectl -n wordpress get pod mariadb-client-test
```

Expected: the directory's path, which later blocks set again by its name, and `Error from server (NotFound)` (no client pod left over). Then, with `<evidence>` the path printed above:

```bash
kubectl apply -f platform/mariadb/tests/client-test.yaml
kubectl -n wordpress wait pod/mariadb-client-test --for=condition=Ready --timeout=120s
kubectl -n wordpress exec mariadb-client-test -- sh -c \
  'MYSQL_PWD="$(cat /etc/russetleaf/root/password)" mariadb-dump -h mariadb-primary.wordpress.svc.cluster.local -u root --ssl --ssl-ca=/etc/russetleaf/internal-ca/ca.crt --single-transaction --routines --triggers wordpress' \
  | gzip > "<evidence>/mariadb-wordpress.sql.gz"
job="wordpress-6h-manual-$(date -u +%Y%m%d%H%M)"
kubectl -n wordpress create job --from=cronjob/wordpress-6h "${job}"
kubectl -n wordpress wait "job/${job}" --for=condition=Complete --timeout=600s
ls -l "<evidence>/mariadb-wordpress.sql.gz"
```

Expected: `pod/mariadb-client-test created` and `condition met`; the Job `created` and `condition met`; the dump file, larger than a few kilobytes. The dump is the evidence copy; the backup Job's object in `rl-onprem-db-backups-9qod2kqx` keeps a second copy under the bucket's own retention. The CronJob name `wordpress-6h` (MariaDB Operator's CronJob for the `Backup` `wordpress-6h`, which `platform/mariadb/README.md` uses the same way) is not documented by MariaDB Operator: not documented; confirm at the drill, with `kubectl -n wordpress get cronjobs`.

**2. Preserve: the object cache.** Valkey keeps no data on disk, so this dump is the only copy of what the cache served. Only the ACL user `admin` may make it; its password goes from the Secret straight into `valkey-cli`'s environment (`VALKEYCLI_AUTH`), never onto a command line. The dump is written to a file inside the pod and copied out, rather than sent to standard output, which with a transfer that skips the disk would keep the end-of-file mark in the file. First check, changing nothing, that `admin` may run the two commands this runbook needs (`SYNC`, which the transfer uses, and `FLUSHALL`, in step 7) and that the server's data directory and the pod's `/tmp` are writable:

```bash
kubectl -n wordpress get secret valkey-users -o jsonpath='{.data.admin}' | base64 -d \
  | kubectl -n wordpress exec -i deployment/valkey -c valkey -- sh -c \
    'export VALKEYCLI_AUTH="$(cat)"; c="valkey-cli -h 127.0.0.1 --user admin --no-auth-warning"
     $c ACL DRYRUN admin SYNC; $c ACL DRYRUN admin FLUSHALL
     d="$($c CONFIG GET dir | tail -1)"; echo "dir: ${d}"
     test -w "${d}" && echo "data dir writable" || echo "data dir NOT writable"
     test -w /tmp && echo "tmp writable" || echo "tmp NOT writable"'
```

Expected: `OK` twice (the `admin` ACL, `~* &* +@all`, includes `+sync` and `+flushall`); the data directory's path; `data dir writable`; `tmp writable`. On `tmp NOT writable` (the container's root file system is read-only), use the data directory's path in place of `/tmp` below. Then make the dump and copy it out:

```bash
kubectl -n wordpress get secret valkey-users -o jsonpath='{.data.admin}' | base64 -d \
  | kubectl -n wordpress exec -i deployment/valkey -c valkey -- sh -c \
    'VALKEYCLI_AUTH="$(cat)" valkey-cli -h 127.0.0.1 --user admin --no-auth-warning --rdb /tmp/valkey.rdb'
pod="$(kubectl -n wordpress get pods -l app.kubernetes.io/name=valkey -o jsonpath='{.items[0].metadata.name}')"
kubectl -n wordpress cp -c valkey "${pod}:/tmp/valkey.rdb" "<evidence>/valkey.rdb"
kubectl -n wordpress exec deployment/valkey -c valkey -- rm -f /tmp/valkey.rdb
ls -l "<evidence>/valkey.rdb"
```

Expected: `Transfer finished with success.` (or the server's equivalent); the copy finishes without error; a non-empty `valkey.rdb`. Two points are confirmed at the staging drill, since the Valkey documentation does not state them: that the server produces the dump with no persistence configured (`save ""`), and that the image has the `tar` that `kubectl cp` needs. If the transfer fails, record the error in the thread and go on: the database dump is the main evidence.

**3. Preserve: hash and upload.** Write a manifest of hashes, then upload the directory to the evidence bucket with the `forensic-upload` permission set (step 7.13):

```bash
cd "<evidence>" && sha256sum -- * > SHA256SUMS && cat SHA256SUMS
```

Expected: one line per file. **Pending (step 7.13):** the evidence bucket is `rl-org-forensic-evidence-<suffix>`, its suffix read from `russetleaf-infra/envs/security`'s outputs once step 7.13 applies it, and the workstation profile for the `forensic-upload` permission set is proposed as `rl-logs-forensic-upload` (**pending the operator**: a new naming-standard rule, [step 7.14 spec](https://docs.russetleaf.dev/specs/phase-1/7.14-incident-runbooks/), decision 2). Until then, keep the directory on the workstation, unchanged, and upload it as the forensics runbook says once that runbook exists. If a pod was involved (an unknown plugin, a shell), follow `compromised-container.md` now, before anything is deleted.

**4. Remove access.** Delete each unknown account, reassigning its content to `rl-admin` so that nothing is deleted unseen; the content is reviewed in step 6. Find `rl-admin`'s ID first:

```bash
kubectl -n wordpress exec deployment/wordpress -c wordpress -- wp user get rl-admin --field=ID
```

Expected: a number, `<admin id>`. Then, for each unknown account `<id>`:

```bash
kubectl -n wordpress exec deployment/wordpress -c wordpress -- wp user delete <id> --reassign=<admin id>
```

Expected: `Success: Removed user <id> from https://russetleaf.dev.` (or the same with the staging address). Then check, changing nothing, that the paths into the admin area are as built:

- **The admin allow-list** (step 5.8): the accounts allowed to sign in with Google are only the operator's; any other entry is removed by a pull request.
- **Cloudflare Access:** in the Cloudflare dashboard (sign-in: **Sign in with Google**, choosing the personal Google Account, then a touch of `yubikey-primary` at Google and again at Cloudflare; the password fallback is in the Bitwarden item `Cloudflare russetleaf - operator login`), open **Zero Trust**, then **Access controls**, then **Applications**, and open the application for `russetleaf.dev/wp-admin`: its policy is `operator`, allowing only the operator's address. Any other rule means the Cloudflare account itself may be compromised: follow the credential leak runbook for it.

**5. End every session.** The keys and salts sign every login cookie; new values sign everyone out ([`wp-config-sample.php`](https://raw.githubusercontent.com/WordPress/WordPress/master/wp-config-sample.php): "You can change these at any point in time to invalidate all existing cookies."). They are generated in the cluster into `wordpress-salts` (step 5.2, decision 2A), so they are rotated there, never with `wp config shuffle-salts`. Record the current values' fingerprint, ask External Secrets for new values, and restart WordPress so it reads them:

```bash
kubectl -n wordpress get secret wordpress-salts -o json | jq -cS '.data' | sha256sum | cut -c1-12
kubectl -n wordpress annotate externalsecret wordpress-salts force-sync="$(date +%s)" --overwrite
sleep 20
kubectl -n wordpress get secret wordpress-salts -o json | jq -cS '.data' | sha256sum | cut -c1-12
kubectl -n wordpress rollout restart deployment/wordpress
kubectl -n wordpress rollout status deployment/wordpress --timeout=300s
```

Expected: two different 12-character fingerprints (the values changed; none is printed); `deployment.apps/wordpress restarted`; `successfully rolled out`. A browser session from before the rotation is now signed out. If the fingerprints match, the `ExternalSecret` did not regenerate: check `kubectl -n wordpress get externalsecret wordpress-salts` and, once step 5.2's rotation job covers `wordpress-salts`, run that job instead ([`platform/secret-rotation/README.md`](../../platform/secret-rotation/README.md), "Running it by hand"). Whether `force-sync` makes the `Password` generator issue new values for an `ExternalSecret` with `refreshPolicy: OnChange` is not yet shown on the cluster, and the rotation job's salts stage exists only on step 5.2's unmerged branch; both are tracked as a **Deferred** row of the [improvements list](https://docs.russetleaf.dev/phase-1-russetleaf-dev/improvements/) (I1-181), due at this runbook's staging drill.

**6. Restore content from before the compromise.** When injected content cannot be removed post by post with confidence, restore the newest backup taken before the time found in check 4. MariaDB Operator picks it from the `Backup` `wordpress-6h` by `targetRecoveryTime`. Write the object to a file:

```bash
install -d -m 700 ~/.local/state/russetleaf/emergency
vim ~/.local/state/russetleaf/emergency/restore-wordpress.yaml
```

with this content, `<time>` being the compromise time in UTC (RFC 3339, for example `2026-12-29T14:00:00Z`):

```yaml
apiVersion: k8s.mariadb.com/v1alpha1
kind: Restore
metadata:
  name: restore-wordpress-incident
  namespace: wordpress
spec:
  mariaDbRef:
    name: mariadb
  backupRef:
    name: wordpress-6h
  targetRecoveryTime: "<time>"
```

Then:

```bash
kubectl apply -f ~/.local/state/russetleaf/emergency/restore-wordpress.yaml
kubectl -n wordpress wait restore/restore-wordpress-incident --for=condition=Complete --timeout=1800s
kubectl -n wordpress get restore restore-wordpress-incident
```

Expected: `created`, then `condition met`, and the `Restore` `COMPLETE` `True`. Everything written after that backup is lost, the attacker's changes and any genuine ones, so record in the thread which backup was used. Then:

- **Re-apply the erasure log** (step 5.12): subjects erased after that backup must be erased again before the site serves the restored data. **Pending (step 5.12):** the re-apply command is not built yet; until it is, keep the site in maintenance and erase each logged subject by hand as the data-subject request runbook (`data-subject-request.md`) does.
- **Repeat checks 2 and 3**: the unknown accounts and the injected content are gone; if the restored backup still holds them, the compromise is older than check 4 found: restore an earlier backup.
- **Repeat steps 4 and 5** if the restore brought back accounts or the old sessions' users.

Then delete the `Restore` object, which is not kept in Git:

```bash
kubectl delete -f ~/.local/state/russetleaf/emergency/restore-wordpress.yaml
```

Expected: `deleted`.

**7. Flush the object cache,** after the restore and the account removals, so that no cached copy of the injected content or of a deleted account is served. As `admin`, synchronously:

```bash
kubectl -n wordpress get secret valkey-users -o jsonpath='{.data.admin}' | base64 -d \
  | kubectl -n wordpress exec -i deployment/valkey -c valkey -- sh -c \
    'VALKEYCLI_AUTH="$(cat)" valkey-cli -h 127.0.0.1 --user admin --no-auth-warning FLUSHALL SYNC'
curl -s https://russetleaf.dev/ | grep -c '<injected text>'
```

Expected: `OK`, then `0` for a phrase of the injected content. Delete the MariaDB client pod:

```bash
kubectl delete -f platform/mariadb/tests/client-test.yaml
```

Expected: `pod "mariadb-client-test" deleted`.

**8. Hand off:**

- Personal data that may have been read: the personal-data breach runbook (`personal-data-breach.md`, step 5.12; **Pending**: not on `russetleaf-docs` `main` yet), whose 72-hour clock started when the exposure was found.
- Every credential WordPress holds (the database user, Valkey's password, the media key, the SES SMTP credentials), and any the attacker could have read: the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/); the rotation job covers the database and Valkey passwords ([`platform/secret-rotation/README.md`](../../platform/secret-rotation/README.md)).
- The postmortem, within a week ([ADR 1023](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1023-reliability-practice/)).

## Escalation

- A plugin nobody installed, a shell, or any sign of code run in the pod: the forensics runbook (`compromised-container.md`, step 7.13), then treat the image as suspect and redeploy from a known-good digest.
- Signs that the attacker reached the cluster beyond WordPress (a new ClusterRoleBinding, a workload outside Argo CD): [`cluster-compromise.md`](cluster-compromise.md).
- A vulnerability with no fix: `emergency-vulnerability.md` (step 7.14) to block it at Cloudflare.

## Related

- [`incident-response.md`](incident-response.md), [`emergency-change.md`](emergency-change.md), [`ValkeyDown.md`](ValkeyDown.md), [`platform/mariadb/README.md`](../../platform/mariadb/README.md) (the client pod and the backups), [`platform/valkey/README.md`](../../platform/valkey/README.md) (the ACL users).
- WP-CLI: [`wp user delete`](https://developer.wordpress.org/cli/commands/user/delete/) (`--reassign`). Valkey: [the CLI](https://valkey.io/topics/cli/) (`--rdb`, `VALKEYCLI_AUTH`), [`FLUSHALL`](https://valkey.io/commands/flushall/). MariaDB Operator: [logical backups](https://github.com/mariadb-operator/mariadb-operator/blob/v26.10.2/docs/logical_backup.md) (`Restore`, `targetRecoveryTime`). External Secrets: [ExternalSecret](https://external-secrets.io/latest/api/externalsecret/) (the `force-sync` annotation).
- The [runbook index](https://docs.russetleaf.dev/runbooks/).
