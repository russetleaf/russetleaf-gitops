# Runbook: roll back data

- **Alert:** none (a runbook for a situation, not an alert)
- **Severity:** critical
- **Components:** MariaDB Operator, the `MariaDB` `mariadb` in `wordpress`, the backup bucket `rl-onprem-db-backups-9qod2kqx`, the restore key (IAM user `rl-onprem-db-restore`), the PreSync backup `wordpress-presync`
- **Related decisions:** [ADR 1016, rollback strategy](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1016-rollback-strategy/), [ADR 1043, database encryption](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/)

> [!WARNING]
> Draft, not yet checked by the verifier and not yet rehearsed. Step 5.7 wrote the section "Restore before a promotion"; step 7.8 completes the runbook (data loss and corruption in general, RDS and S3 restores, re-applying the current passwords) and rehearses it with the monthly restore test.

## Summary

The `wordpress` database must go back to an earlier state. Every dump in the backup bucket holds the `wordpress` database only, written by the six-hourly `wordpress-6h` and by `wordpress-presync` before every sync of the Application `wordpress`; MariaDB Operator's `Restore` takes "the closest backup available" at or before its `targetRecoveryTime`, so a restore names a time, never a file.

## Symptoms

- A promotion with the label `schema-change` broke the site after `wordpress-update-db` upgraded the database ([`rollback-applications.md`](rollback-applications.md)).
- Step 7.8 adds the other cases.

## Impact

Everything written to the database after the dump restored is lost: comments, edits, new posts and users. The incident thread records the window.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. The time the bad sync started (UTC), the target of the restore:

    ```bash
    kubectl -n argocd get application wordpress -o jsonpath='{.status.operationState.startedAt}{"\n"}'
    ```

    Expected: a time such as `2027-01-12T15:04:05Z`, a few minutes before the site broke. When a later sync has run since (the revert, a self-heal), take the start of the promotion's sync from the Application's history instead: `kubectl -n argocd get application wordpress -o jsonpath='{range .status.history[*]}{.deployStartedAt} {.revision}{"\n"}{end}'`, the line whose revision is the promotion's merge commit.

2. The PreSync backup of that sync completed:

    ```bash
    kubectl -n wordpress get backup wordpress-presync -o jsonpath='{.metadata.creationTimestamp} {.status.conditions[?(@.type=="Complete")].reason}{"\n"}'
    ```

    Expected: `JobComplete`. When a later sync has replaced it, the dump is still in the bucket: the later sync only adds a newer one, and the target of the restore time selects the older.

## Likely causes

Not applicable: this runbook restores, whatever the cause; [`rollback-applications.md`](rollback-applications.md) diagnoses a promotion.

## Fixes

### Restore before a promotion

Risk: high: data written since the dump is lost. Reversible: no, except by another restore from a newer dump. Commands, recorded in the incident thread.

1. Revert the promotion first ([`rollback-applications.md`](rollback-applications.md)), so no sync is running and the older code is in place; merge no other change to `russetleaf-gitops` until step 5 is done, since a sync during the restore would take a dump of the state being replaced.
2. Create the Secret of the restore key and the `Restore`, aimed at one second before the bad sync started, so the newest dump at or before it is the PreSync backup of that sync. Paste the start time from Checks step 1 into the first line, replacing the example; the `Restore`'s name is proposed, pending a naming rule:

    ```bash
    sync_started='2027-01-12T15:04:05Z'
    target="$(date -u -d "${sync_started} - 1 second" +%Y-%m-%dT%H:%M:%SZ)"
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
    kubectl -n wordpress wait externalsecret/mariadb-restore-s3 --for=condition=Ready --timeout=2m
    kubectl apply -f - <<EOF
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
    EOF
    ```

    Expected: `externalsecret.external-secrets.io/mariadb-restore-s3 created`, `condition met`, and `restore.k8s.mariadb.com/wordpress-rollback created`.

3. Wait for the restore, and read which dump it took:

    ```bash
    kubectl -n wordpress wait restore/wordpress-rollback --for=condition=Complete --timeout=30m
    kubectl -n wordpress get restore wordpress-rollback -o jsonpath='{.status.conditions[?(@.type=="Complete")].reason}{"\n"}'
    kubectl -n wordpress logs job/wordpress-rollback | grep -i backup | head -5
    ```

    Expected: `condition met`, the reason `JobComplete`, and a log line naming the dump `backup.<time>.sql` (with its compression suffix) whose time is the bad sync's PreSync backup, minutes before `sync_started`.

4. Clear WordPress's object cache, which still holds rows from the replaced state, and check the database version matches the code again:

    ```bash
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp cache flush
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp core update-db --dry-run
    ```

    Expected: `Success: The cache was flushed.` and `WordPress database already at latest db version <n>.`

5. Delete the objects of the restore:

    ```bash
    kubectl -n wordpress delete restore wordpress-rollback
    kubectl -n wordpress delete externalsecret mariadb-restore-s3
    ```

    Expected: both reported `deleted`. Then record in the incident thread the window of lost data, from the dump's time to the end of step 3.

A logical dump drops and recreates the tables it holds, but leaves alone any table the bad release created that the dump does not hold; those are listed with `kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp db tables --all-tables` and compared with the previous release's, and left in place unless they cause errors.

## Escalation

A restore that fails (reason `JobFailed`): stop, keep the site on the reverted code, and follow `platform/mariadb/README.md`'s restore test to restore the same dump into a scratch instance and read the error; MariaDB Operator's documentation and issues are the vendor's support.

## Related

- [`rollback-applications.md`](rollback-applications.md)
- `platform/mariadb/README.md`, the restore test
- `apps/wordpress/base/backup-presync.yaml`
