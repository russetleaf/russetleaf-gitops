# The seed of aws.russetleaf.dev

The Job `seed-from-dev` copies russetleaf.dev's latest database dump and its media into aws.russetleaf.dev's demo stack, deployed by the Application `seed-from-dev` ([`bootstrap/aws/seed-from-dev.yaml`](../../bootstrap/aws/seed-from-dev.yaml)) with manual sync only. Built ahead in Phase 3 [step 3.2](https://docs.russetleaf.dev/specs/phase-3/3.2-seed-and-snapshot-cycle/); no cluster syncs it yet, since the root Application of `bootstrap/aws` comes from Phase 3 step 2.1.

## What is here

| Path | What it holds |
| --- | --- |
| `kustomization.yaml` | The namespace `wordpress`, the labels, and the ConfigMap `seed-from-dev-config` with the buckets' and endpoints' names |
| `serviceaccount.yaml` | `seed-job`, which EKS Pod Identity associates with `rl-aws-seed-job-copy` (step 1.7); no token mounted |
| `networkpolicy.yaml` | No ingress; egress to DNS, the Pod Identity Agent, the three buckets, RDS Proxy and Valkey only |
| `job.yaml` | The Job, an Argo CD Sync hook: `fetch` (the dump and the media), `token` (the IAM token), `import` (the MariaDB client through RDS Proxy), then `wordpress` (WP-CLI's address replacement and the cache flush) |

## When the seed runs

The seed runs once, for the first demo, when no final snapshot exists and the database `demo-up` creates is empty. Every later `demo-up` restores the newest final snapshot, `rl-aws-wordpress-final-<yyyymmddthhmmssz>` (step 1.6, decision 1), and the seed does not run. A later seed is always deliberate: it replaces the demos' own content with russetleaf.dev's latest, and the previous final snapshot and the last `demo-down` dump still hold what it replaced.

## Seed and re-seed procedure

The seed runs in a demo, after the Application `wordpress` is `Synced` and `Healthy` (its `db-setup` Job has created the user `wordpress`, and the Secrets `wordpress-salts` and `wordpress-valkey-auth` exist).

1. Confirm the cluster and the state: `kubectl config current-context` names `rl-use1`; `argocd app get wordpress` shows `Synced` and `Healthy`; for a first seed, `aws rds describe-db-snapshots --snapshot-type manual --query 'DBSnapshots[].DBSnapshotIdentifier'` lists no name starting `rl-aws-wordpress-final-`. For a re-seed it lists the snapshots that keep the demos' content.
2. Sync the Application by hand: `argocd app sync seed-from-dev`.
3. Watch the Job to the end: `kubectl -n wordpress wait --for=condition=complete job/seed-from-dev --timeout=30m`, then `kubectl -n wordpress logs job/seed-from-dev --all-containers` prints `downloaded mariadb/...`, `media synced to rl-aws-media-...`, `dump imported through ...`, the two replacement reports and `Success: The cache was flushed.`
4. Check the site: aws.russetleaf.dev shows the same posts and images as russetleaf.dev, and no page links to `https://russetleaf.dev` or `https://media.russetleaf.dev` where russetleaf.dev links to itself (the step's acceptance criteria).

A failed Job is not retried (`backoffLimit: 0`); read its logs, fix the cause and sync again, which deletes the failed run first. The Job is deleted a day after it finishes.

## Agent's choices

Recorded in the step 3.2 spec's build notes, for the operator to overturn:

- **Four containers, not two:** the WordPress image has WP-CLI but no MariaDB client, so the import runs in the MariaDB client image that `apps/db-setup` pins, and the IAM token is made in its own container just before the import.
- **Two replacements:** russetleaf.dev's media are served from `media.russetleaf.dev`, so `://media.russetleaf.dev` is replaced before `://russetleaf.dev`; aws.russetleaf.dev serves its media on its own domain ([ADR 3009](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3009-edge-waf-on-cloudfront-free-plan/)), so no stored option of the offload plugin needs setting: S3 Uploads takes its address from `S3_UPLOADS_BUCKET_URL`, set by the chart.
- **The same AWS CLI image as `apps/db-setup`** (`docker.io/amazon/aws-cli`, by digest) rather than `public.ecr.aws/aws-cli/aws-cli`, so one image is pinned and updated by Renovate.

## Pending

Each is marked `PENDING` in the files.

- **Decision 1 of the step 3.2 spec,** the commenters' and users' personal data in the copy: the `wordpress` container has a marked place for it, and nothing is built until the answer. Until then the Job refuses to run: its first container stops it unless `SEED_PERSONAL_DATA` names a handled value, and that variable has no default and no value is handled yet, so a manual sync fails before anything is copied.
- **Decision 2 of the step 3.2 spec,** the trust anchor for the proxy's TLS: the import and WP-CLI check the proxy's certificate against the system's CA bundle, not the RDS CA bundle the spec first named, because RDS Proxy presents certificates from AWS Certificate Manager.
- **Decision 3 of the step 3.2 spec,** the egress: no STS (Pod Identity's agent on the node fetches the credentials), and the agent and Valkey (which the cache flush needs) added to the spec's first list.
- **Blocked by Phase 1 step 4.5:** the dump bucket's name, prefix and file name (`BACKUP_*`), and `rl-aws-seed-job-copy`'s grants on that bucket and its key (step 1.7).
- **Per-demo values:** the proxy and Valkey endpoints and the media buckets' suffixes, as in [`apps/wordpress/overlays/aws`](../wordpress/overlays/aws/README.md#pending).
- **Step 1.6:** db.php's `iam` mode, which WP-CLI needs; and if the spike takes the plan's fallback, the synced password in place of the `token` container.
- **Chart extension 5:** Valkey over TLS, which the cache flush needs as the site's pods do.
- **The CPU limits** of the four containers (`"1"` on three, 500m on `token`): [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/) sets no CPU limit by default and names no neighbor these protect, so they depart from it. They are improvement I1-211, settled with decision 3 of the Phase 3 step 2.2 spec ([`russetleaf-docs` #636](https://github.com/russetleaf/russetleaf-docs/pull/636)): removed, with Checkov's `CKV_K8S_11` recorded in the baseline, or kept under an update to the ADR.
- **The WordPress image's tag and digest** (Phase 1 steps 5.1 and 5.3), in `kustomization.yaml`'s `images` list, the same image as the WordPress values'.
- **For the verifier,** before the first run: the WP-CLI, AWS CLI and MariaDB client commands and options against their documentation for the pinned versions, including whether the MariaDB client needs an option to send the token in clear text, and whether the MariaDB image has `/etc/ssl/certs/ca-certificates.crt`.
- **The test** of the Job's steps against a copy of a real dump in the ci test cluster with a MariaDB stand-in (the spec's tasks).

## Checks

`tools/render_manifests.py` renders the Application into `rendered/aws/seed-from-dev.yaml`; CI checks it with kubeconform and Checkov.
