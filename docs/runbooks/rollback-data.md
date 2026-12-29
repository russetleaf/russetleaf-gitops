# Runbook: roll back data

- **Alert:** none (a runbook for a situation, not an alert)
- **Severity:** critical
- **Components:** MariaDB Operator, the `MariaDB` `mariadb` in `wordpress`, the backup bucket `rl-onprem-db-backups-9qod2kqx`, the restore key (IAM user `rl-onprem-db-restore`), the PreSync backup `wordpress-presync`
- **Related decisions:** [ADR 1016, rollback strategy](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1016-rollback-strategy/), [ADR 1043, database encryption](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/)

> [!WARNING]
> Draft, not yet rehearsed. The findings of the verifier (2026-12-28) are applied; the `Restore`'s name `wordpress-rollback` is pending the operator's naming rule, so the runbook is not handed over until that rule is decided. Step 5.7 wrote the section "Restore before a promotion"; step 7.8 completes the runbook (data loss and corruption in general, RDS and S3 restores, re-applying the current passwords) and rehearses it with the monthly restore test.

## Summary

The `wordpress` database must go back to an earlier state. Every dump in the backup bucket holds the `wordpress` database only, written by the six-hourly `wordpress-6h` and by `wordpress-presync` before every sync of the Application `wordpress`, and named `backup.<UTC time>.sql.gz` after the time it was taken. MariaDB Operator's `Restore` takes the dump named by its `targetRecoveryTime`: the operator's `GetBackupTargetFile` (`pkg/backup/processor.go`, v26.10.2) "returns the backup file whose timestamp is closest to, but not after, the target recovery time", and a dump whose time equals the target is taken at once. The PreSync dump of a sync is written after the sync starts, so a target before the sync would take the dump before it; the restore below therefore targets the PreSync dump's own time, read from the bucket.

## Symptoms

- A promotion with the label `schema-change` broke the site after `wordpress-update-db` upgraded the database ([`rollback-applications.md`](rollback-applications.md)).
- Step 7.8 adds the other cases.

## Impact

Everything written to the database after the dump restored is lost: comments, edits, new posts and users. The incident thread records the window.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`), the operator's kubeconfig, `gh` signed in, and an AWS session for the profile `rl-onprem-readonly` (`aws sts get-caller-identity --profile rl-onprem-readonly` answers; otherwise sign in as in `platform/mariadb/README.md`, "Signing in to AWS"). The values the Fixes need are kept in files under `/dev/shm/rl-rollback/`, never copied by hand; every block reads them again itself, since a logged block runs in a child shell.

First, a read-only check of the cluster and the AWS session the steps act on:

```bash
kubectl config current-context
aws sts get-caller-identity --profile rl-onprem-readonly --query Arn --output text
gh auth status 2>&1 | grep -E 'Logged in to github.com'
```

Expected: `admin@rl-onprem`; an ARN containing `AWSReservedSSO_` and the permission set's name, with the account ID masked in anything recorded; and `✓ Logged in to github.com account …`. Another context means the kubeconfig points elsewhere: stop and switch to `admin@rl-onprem` first. An error from `aws` means the session has expired: sign in as in `platform/mariadb/README.md`, "Signing in to AWS", and run this block again.

1. The start of the sync that applied the promotion (UTC), found from the merge commit of the newest merged pull request titled `Promote russetleaf-wordpress <version> to production` (sorted by its merge time, since `gh pr list --search` does not guarantee the order of its results) and the Application's sync history, which lists each sync with the revisions it deployed (a later revert or self-heal does not change the entry):

    ```bash
    mkdir -p /dev/shm/rl-rollback
    merge="$(gh pr list --repo russetleaf/russetleaf-gitops --state merged --search 'Promote russetleaf-wordpress in:title' --limit 100 --json title,mergedAt,mergeCommit --jq '[.[] | select(.title | startswith("Promote russetleaf-wordpress"))] | sort_by(.mergedAt) | last | .mergeCommit.oid // empty')"
    echo "Promotion merge commit: ${merge}"
    kubectl -n argocd get application wordpress -o json \
      | jq -r --arg c "${merge}" '[.status.history[]? | select((.revisions // [.revision]) | index($c) != null)] | first | .deployStartedAt // empty' \
      > /dev/shm/rl-rollback/sync-started
    echo "Bad sync started: $(cat /dev/shm/rl-rollback/sync-started)"
    ```

    Expected: the merge commit (40 hexadecimal characters), then `Bad sync started:` and a time such as `2027-01-12T15:04:05Z`, a few minutes before the site broke. An empty time means the history no longer holds that sync (Argo CD keeps the last 10) or the rollback is of another change: stop and escalate.

2. The PreSync dump of that sync: the earliest dump in the bucket taken at or after the sync started, written to the file the restore reads:

    ```bash
    for _ in 1; do
      rm -f /dev/shm/rl-rollback/target
      started="$(cat /dev/shm/rl-rollback/sync-started 2>/dev/null)"
      [ -n "${started}" ] || { echo "sync start: NONE, run step 1 again; nothing chosen"; break; }
      t="$(aws s3 ls --profile rl-onprem-readonly "s3://rl-onprem-db-backups-9qod2kqx/mariadb/" \
        | awk '{print $4}' \
        | awk -v s="${started}" '/^backup\./ {t = $0; sub(/^backup\./, "", t); sub(/\.sql.*$/, "", t); if (t >= s) print t}' \
        | sort | head -n 1)"
      [ -n "${t}" ] || { echo "Sync started ${started}; PreSync dump: NONE, stop and escalate"; break; }
      gap=$(($(date -u -d "${t}" +%s) - $(date -u -d "${started}" +%s)))
      [ "${gap}" -le 900 ] || { echo "Sync started ${started}; first dump after it ${t}, ${gap} s later: not the PreSync dump, stop and escalate"; break; }
      printf '%s\n' "${t}" >/dev/shm/rl-rollback/target
      echo "Sync started ${started}; PreSync dump ${t} (${gap} s later)"
    done
    ```

    Expected: a dump time seconds to a few minutes after the start, such as `Sync started 2027-01-12T15:04:05Z; PreSync dump 2027-01-12T15:04:21Z (16 s later)`, and the file `/dev/shm/rl-rollback/target` written. The block writes nothing and stops on `sync start: NONE` (step 1 found no sync, or the file is gone after a reboot), on `PreSync dump: NONE`, or when the first dump after the start is more than 15 minutes (900 seconds) later, since the restore would then take another dump.

## Likely causes

Not applicable: this runbook restores, whatever the cause; [`rollback-applications.md`](rollback-applications.md) diagnoses a promotion.

## Fixes

### Restore before a promotion

Risk: high: data written since the dump is lost. Reversible: no, except by another restore from a newer dump. Commands, recorded in the incident thread.

1. Revert the promotion first ([`rollback-applications.md`](rollback-applications.md); a hand-off copies that runbook's revert steps in rather than pointing to them) and wait until Argo CD has synced the revert, so the older code is in place; merge no other change to `russetleaf-gitops` until step 7 is done.
2. Turn off automatic sync, first for the root Application, whose self-heal would otherwise put the Application `wordpress`'s policy back from Git, then for `wordpress`, so no sync (a self-heal, a retry) runs during the restore and takes a `wordpress-presync` dump of the state being replaced:

    ```bash
    kubectl -n argocd patch application root --type json -p '[{"op": "remove", "path": "/spec/syncPolicy/automated"}]'
    kubectl -n argocd patch application wordpress --type json -p '[{"op": "remove", "path": "/spec/syncPolicy/automated"}]'
    kubectl -n argocd get application root wordpress -o jsonpath='{range .items[*]}{.metadata.name} automated={.spec.syncPolicy.automated}{"\n"}{end}'
    kubectl -n argocd get application wordpress -o jsonpath='{.status.operationState.phase}{"\n"}'
    ```

    Expected: `application.argoproj.io/root patched` and `application.argoproj.io/wordpress patched`; then `root automated=` and `wordpress automated=`, both empty; then `Succeeded` (no sync running). A phase of `Running` means a sync is still under way: wait for it to end before step 3.

3. Create the Secret of the restore key and the `Restore`, aimed at the PreSync dump's own time from Checks step 2, so `GetBackupTargetFile` takes that dump. The `Restore`'s name is proposed, pending a naming rule:

    ```bash
    target="$(cat /dev/shm/rl-rollback/target 2>/dev/null)"
    if [ -z "${target}" ]; then
      echo "target: NONE, nothing applied"
    else
    echo "Restoring the dump of ${target}"
    kubectl apply -f - <<EOF
    apiVersion: external-secrets.io/v1
    kind: ExternalSecret
    metadata:
      name: mariadb-restore-s3
      namespace: wordpress
    spec:
      refreshInterval: 1h
      secretStoreRef:
        kind: ClusterSecretStore
        name: external-secrets-aws
      target:
        name: mariadb-restore-s3
        creationPolicy: Owner
      data:
        - secretKey: access-key-id
          remoteRef:
            key: rl/onprem/wordpress/db-restore-access-key
            property: access_key_id
        - secretKey: secret-access-key
          remoteRef:
            key: rl/onprem/wordpress/db-restore-access-key
            property: secret_access_key
    EOF
    kubectl -n wordpress wait externalsecret/mariadb-restore-s3 --for=condition=Ready --timeout=2m \
      && kubectl apply -f - <<EOF
    apiVersion: k8s.mariadb.com/v1alpha1
    kind: Restore
    metadata:
      name: wordpress-rollback
      namespace: wordpress
    spec:
      mariaDbRef:
        name: mariadb
      database: wordpress
      targetRecoveryTime: "${target}"
      s3:
        bucket: rl-onprem-db-backups-9qod2kqx
        prefix: mariadb
        endpoint: s3.us-east-1.amazonaws.com
        region: us-east-1
        accessKeyIdSecretKeyRef:
          name: mariadb-restore-s3
          key: access-key-id
        secretAccessKeySecretKeyRef:
          name: mariadb-restore-s3
          key: secret-access-key
        tls:
          enabled: true
      podSecurityContext:
        runAsNonRoot: true
        runAsUser: 999
        runAsGroup: 999
        fsGroup: 999
        seccompProfile:
          type: RuntimeDefault
      securityContext:
        allowPrivilegeEscalation: false
        capabilities:
          drop:
            - ALL
        runAsNonRoot: true
    EOF
    fi
    ```

    The block's two here-documents (`<<EOF`) end with a bare `EOF` at the start of a line, so the body of the `else` branch is not indented; when the block is copied inside the logged wrapper, the wrapper's closing brace goes on a line of its own after `fi`, never on the `EOF` line, which would break the here-document. A hand-off copies the block with the Markdown list's four-space indent removed: a here-document ends only at an `EOF` at the very start of a line, so an indented `EOF` never ends it.

    The security contexts are those of `apps/wordpress/base/backup-presync.yaml`: the namespace enforces the restricted Pod Security profile (`platform/mariadb/base/namespace.yaml`), and MariaDB Operator builds the restore Job's contexts from the `Restore`'s own spec (`buildPodSecurityContextWithUserGroup(restore.Spec.PodSecurityContext, …)` in `pkg/builder/batch_builder.go`), so without them the Job's pods are refused and step 4 only times out.

    Expected: `Restoring the dump of` with the time from Checks step 2, `externalsecret.external-secrets.io/mariadb-restore-s3 created`, `condition met`, and `restore.k8s.mariadb.com/wordpress-rollback created`. `target: NONE, nothing applied` means `/dev/shm/rl-rollback/target` is missing or empty (a reboot since the Checks, or Checks step 2 stopped): nothing was created; run Checks steps 1 and 2 again, then this step. If the ExternalSecret's wait fails, the `Restore` is not created either: read the ExternalSecret's status (`kubectl -n wordpress describe externalsecret mariadb-restore-s3`) and escalate.

4. Wait for the restore, and read which dump it took:

    ```bash
    kubectl -n wordpress wait restore/wordpress-rollback --for=condition=Complete --timeout=30m
    kubectl -n wordpress get restore wordpress-rollback -o jsonpath='{.status.conditions[?(@.type=="Complete")].reason}{"\n"}'
    kubectl -n wordpress logs job/wordpress-rollback --all-containers | grep -i backup | head -5
    if grep -q . /dev/shm/rl-rollback/target 2>/dev/null; then
      kubectl -n wordpress logs job/wordpress-rollback --all-containers | grep -c "backup.$(cat /dev/shm/rl-rollback/target).sql"
    else
      echo "target: NONE, dump not compared"
    fi
    ```

    Expected: `condition met` (which `--for=condition=Complete` also prints when the Job failed, so the reason on the next line decides), the reason `JobComplete`, log lines naming the dump (the restore container prints `💾 Restoring backup:` and the dump's path), and a count of at least `1`: the dump restored is `backup.<target>.sql.gz`, the PreSync dump from Checks step 2. A count of `0` means another dump was restored: stop and escalate before step 5. `target: NONE, dump not compared` means `/dev/shm/rl-rollback/target` is gone (a reboot since step 3): read the dump's path from the log lines above and compare it with the time recorded in the incident thread before step 5.

5. Clear WordPress's object cache, which still holds rows from the replaced state, and check the database version matches the code again:

    ```bash
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp cache flush
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp core update-db --dry-run
    ```

    Expected: `Success: The cache was flushed.`, then `Performing a dry run, with no database modification.` and `Success: WordPress database already at latest db version <n>.` (WP-CLI's `Core_Command.php`). `Success: WordPress database will be upgraded from db version …` instead means the restored database is older than the code: stop and escalate rather than run the upgrade.

6. Delete the objects of the restore and the values kept for it:

    ```bash
    kubectl -n wordpress delete restore wordpress-rollback
    kubectl -n wordpress delete externalsecret mariadb-restore-s3
    rm -rf /dev/shm/rl-rollback
    ```

    Expected: both reported `deleted`. Then record in the incident thread the window of lost data, from the dump's time to the end of step 4.

7. Turn automatic sync back on for the root Application; its self-heal puts the Application `wordpress`'s policy back from Git:

    ```bash
    kubectl -n argocd patch application root --type merge -p '{"spec":{"syncPolicy":{"automated":{"prune":true,"selfHeal":true}}}}'
    kubectl -n argocd wait application/wordpress --for=jsonpath='{.spec.syncPolicy.automated.selfHeal}'=true --timeout=5m
    kubectl -n argocd get application root wordpress -o jsonpath='{range .items[*]}{.metadata.name} {.status.sync.status} {.status.health.status}{"\n"}{end}'
    ```

    Expected: `application.argoproj.io/root patched`, `application.argoproj.io/wordpress condition met`, then `root Synced Healthy` and `wordpress Synced Healthy`.

A logical dump drops and recreates the tables it holds, but leaves alone any table the bad release created that the dump does not hold; those are listed with `kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp db tables --all-tables` and compared with the previous release's, and left in place unless they cause errors.

## Escalation

A restore that fails (reason `JobFailed`): stop, keep the site on the reverted code, and follow `platform/mariadb/README.md`'s restore test to restore the same dump into a scratch instance and read the error; MariaDB Operator's documentation and issues are the vendor's support.

## Related

- [`rollback-applications.md`](rollback-applications.md)
- `platform/mariadb/README.md`, the restore test
- `apps/wordpress/base/backup-presync.yaml`
