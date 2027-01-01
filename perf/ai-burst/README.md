# `perf/ai-burst/`: the AI pipeline burst test

The Jobs of Phase 2 [step 2.6](https://docs.russetleaf.dev/specs/phase-2/2.6-burst-test/) ([ADR 1024](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1024-performance-and-stress-testing/)): 500 staging posts made by WP-CLI, queued 200, 350 and 500 at a time by `russetleaf-llm-summarizer`'s `perf/burst.py`, and removed afterwards. Everything runs in `wordpress-staging` while staging is up; Argo CD never syncs this folder, and nothing here touches production.

## What is here

- `burst-posts.php`: the WP-CLI script, `create <count>`, `reset` or `delete`; it runs only where WordPress's environment type is `staging`, and `create` refuses to run if `SUMMARY_QUEUE_URL` is set, so publishing the posts queues nothing.
- `kustomization.yaml`: the script as the ConfigMap `burst-posts`, and the network policies.
- `networkpolicy.yaml`: the `CiliumNetworkPolicy`s `burst-posts`, `burst-send` and `burst-posts-mariadb` ("Network flows", below).
- `posts-job.yaml`: the Job `burst-posts-<action>`, WP-CLI in staging WordPress's own image, built as the staging scrub's Job (step 5.6): the database user from `wordpress-db-active`, throwaway keys and salts, no Valkey.
- `send-job.yaml`: the Job `burst-send-<run>`, `perf/burst.py` in the summarizer's image, with the staging WordPress credential's send-only key as files. Its Secret's name and keys are placeholders until step 1.2's decision 6 and step 1.4's decision 2 settle them. Its image and the script's path in it are **pending Phase 2 step 2.6's decision 1** (which image runs the burst sender), since step 2.4's `Dockerfile` copies only `src/` and `prompts/`, not `perf/` (the comment at the top of the file).

The posts are 500 published posts titled `Burst test post 001` to `500`, each six of twelve paragraphs written for the test, tagged `burst-test`.

## Running it

From the workstation with the WireGuard tunnel up, staging running, and a kubeconfig that can create Jobs and ConfigMaps in `wordpress-staging`. The expected drain time is written in the results page before the first run (spec 2.6), and the summarizer's daily sweep is suspended for the session, since it would otherwise queue every burst-test post without a summary on its own schedule.

### Suspend the daily sweep

Argo CD's self-heal reverts a `kubectl patch` of the sweep's `CronJob`, so the sweep is suspended through Git, as the MariaDB backup schedule is ([`MariaDBBackupTooOld`](../../docs/runbooks/MariaDBBackupTooOld.md)). **PENDING:** step 2.4's chart is not built yet, so the value `sweep.suspend`, the `CronJob` `post-summarizer-sweep` and the namespace `post-summarizer-staging` are placeholders for the names that chart sets; the namespace also waits on Phase 2 step 1.2's decision 7 (its option C puts the sweep in `post-requeue-staging`).

From a clone of `russetleaf-gitops` on an up-to-date `main`, make the branch and open the staging overlay's values:

```bash
git switch -c 2.6-sweep-suspend origin/main
vim apps/post-summarizer/overlays/onprem-staging/values.yaml
```

In `vim`, set `suspend: true` under `sweep:` (add both lines if they are missing), then save and quit with `:wq`.

Commit, push and open the pull request from the repository's template:

```bash
git add apps/post-summarizer/overlays/onprem-staging/values.yaml
git commit -S -m "Step 2.6: suspend the staging summary sweep for the burst test"
git push -u origin 2.6-sweep-suspend
gh pr create --title "Step 2.6: suspend the staging summary sweep for the burst test" --body-file .github/pull_request_template.md
```

Expected: the commit signed, the branch pushed, and the pull request's address printed. On GitHub, fill in the pull request's summary, its **Change** section and its checklist (**Edit** on its description, then **Update comment**): the pull request changes what Argo CD syncs, so it is a production change ([ADR 1063](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1063-change-management/)), and its **Change** section gives the type, risk, impact, test, rollback and window of the suspension.

Merge it once its checks pass, and check the `CronJob` once Argo CD has synced it:

```bash
gh pr checks 2.6-sweep-suspend --watch && gh pr merge 2.6-sweep-suspend --squash
kubectl -n post-summarizer-staging get cronjob post-summarizer-sweep -o jsonpath='{.spec.suspend}{"\n"}'
```

Expected: every check passing and the pull request merged; then `true` (if it prints `false`, Argo CD has not synced yet: run the last command again after a minute).

After the clean-up below, resume the sweep the same way, on a branch `2.6-sweep-resume` with `suspend: false`, and check that the last command prints `false`.

The posts Jobs run in the image staging WordPress runs, by its digest, read from WordPress's staging overlay. **PENDING:** the overlay `apps/wordpress/overlays/onprem-staging/values.yaml` and its `image.digest` key are placeholders for the names Phase 1 [step 5.6](https://docs.russetleaf.dev/specs/phase-1/5.6-on-demand-staging/) (on-demand staging) sets when it builds the overlay; neither exists on `main` yet. Every block that reads a digest accepts it only when the overlay has exactly one line starting with two spaces and `digest:` (the `digest` key under `image:`), and its value is `sha256:` followed by 64 lowercase hexadecimal characters, unquoted; that check was tried on sample overlay files only (a valid digest, an empty value, a quoted value, two digest lines and a missing file), since the overlay does not exist yet, and is tried again on the real overlay once step 5.6 builds it.

First, check the digest before anything is created:

```bash
OVERLAY=apps/wordpress/overlays/onprem-staging/values.yaml
WP_DIGEST="$(sed -n 's/^  digest: //p' "${OVERLAY}")"
if [ "$(grep -c '^  digest: ' "${OVERLAY}")" != 1 ] || ! printf '%s\n' "${WP_DIGEST}" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
  echo "The WordPress staging overlay needs exactly one digest line, sha256: and 64 lowercase hexadecimal characters"
else
  echo "WordPress digest: ${WP_DIGEST}"
fi
```

Expected: `WordPress digest: sha256:` followed by 64 hexadecimal characters. If it prints `The WordPress staging overlay needs exactly one digest line, sha256: and 64 lowercase hexadecimal characters`, the overlay has no digest, more than one, or one in another form (quoted, upper case, short): stop here and check the overlay's file before going on.

Then create the script's ConfigMap and the posts. The block checks the digest again, since a logged block runs in a child shell and sees nothing an earlier block set, and creates nothing unless the digest passes:

```bash
OVERLAY=apps/wordpress/overlays/onprem-staging/values.yaml
WP_DIGEST="$(sed -n 's/^  digest: //p' "${OVERLAY}")"
if [ "$(grep -c '^  digest: ' "${OVERLAY}")" != 1 ] || ! printf '%s\n' "${WP_DIGEST}" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
  echo "No valid WordPress digest in the staging overlay: nothing created"
else
  kubectl apply -k perf/ai-burst
  sed -e "s/IMAGE_DIGEST/${WP_DIGEST}/" -e 's/ACTION/create/g' perf/ai-burst/posts-job.yaml | kubectl create -f -
  kubectl -n wordpress-staging wait --for=condition=complete --timeout=20m job/burst-posts-create
fi
```

Expected: `configmap/burst-posts`, the three `ciliumnetworkpolicy.cilium.io` objects and `job.batch/burst-posts-create` created, then `job.batch/burst-posts-create condition met`. If it prints `No valid WordPress digest in the staging overlay: nothing created`, go back to the check above.

Turn the posts' IDs into the ConfigMap `burst-ids` that the sender reads (the IDs are not secret):

```bash
kubectl -n wordpress-staging logs job/burst-posts-create | sed -n 's/^RL_BURST_IDS //p' | tr ' ' '\n' > "${XDG_RUNTIME_DIR}/burst-ids.txt"
wc -l < "${XDG_RUNTIME_DIR}/burst-ids.txt"
kubectl -n wordpress-staging create configmap burst-ids --from-file=ids.txt="${XDG_RUNTIME_DIR}/burst-ids.txt"
```

Expected: `500`, then `configmap/burst-ids created`.

Each run, once the queue and the summarizer are back at zero, with the digest of the summarizer image staging runs (read from the summarizer's staging overlay, in the same way as WordPress's digest above), the run's name and its count. **PENDING:** the overlay `apps/post-summarizer/overlays/onprem-staging/values.yaml` and its `image.digest` key are placeholders for the names step 2.4's chart sets, as the sweep's value is above, and which image runs the sender waits on step 2.6's decision 1 (the comment at the top of `send-job.yaml`).

First, check the digest before anything is created, with the same check as WordPress's digest above (tried on sample files only, as there):

```bash
OVERLAY=apps/post-summarizer/overlays/onprem-staging/values.yaml
SUMMARIZER_DIGEST="$(sed -n 's/^  digest: //p' "${OVERLAY}")"
if [ "$(grep -c '^  digest: ' "${OVERLAY}")" != 1 ] || ! printf '%s\n' "${SUMMARIZER_DIGEST}" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
  echo "The summarizer staging overlay needs exactly one digest line, sha256: and 64 lowercase hexadecimal characters"
else
  echo "Summarizer digest: ${SUMMARIZER_DIGEST}"
fi
```

Expected: `Summarizer digest: sha256:` followed by 64 hexadecimal characters. If it prints `The summarizer staging overlay needs exactly one digest line, sha256: and 64 lowercase hexadecimal characters`, the overlay has no digest, more than one, or one in another form: stop here and check the overlay's file before going on.

Then start the run. The block checks the digest again, since a logged block runs in a child shell and sees nothing an earlier block set, and creates nothing unless the digest passes:

```bash
OVERLAY=apps/post-summarizer/overlays/onprem-staging/values.yaml
SUMMARIZER_DIGEST="$(sed -n 's/^  digest: //p' "${OVERLAY}")"
if [ "$(grep -c '^  digest: ' "${OVERLAY}")" != 1 ] || ! printf '%s\n' "${SUMMARIZER_DIGEST}" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
  echo "No valid summarizer digest in the staging overlay: nothing created"
else
  sed -e "s/IMAGE_DIGEST/${SUMMARIZER_DIGEST}/" -e 's/RUN_NAME/burst-200-1/g' -e 's/"COUNT"/"200"/' perf/ai-burst/send-job.yaml | kubectl create -f -
  kubectl -n wordpress-staging wait --for=condition=complete --timeout=10m job/burst-send-burst-200-1
  kubectl -n wordpress-staging logs job/burst-send-burst-200-1 | grep '^RL_BURST '
fi
```

Expected: `job.batch/burst-send-burst-200-1 created`, then `job.batch/burst-send-burst-200-1 condition met`, then one `RL_BURST` line whose `sent` equals `count` and whose `failed` is `0`; its `started_at` is the run's start for the drain time. If it prints `No valid summarizer digest in the staging overlay: nothing created`, go back to the check above.

Between runs, clear the summaries so the next run summarizes every post again:

```bash
OVERLAY=apps/wordpress/overlays/onprem-staging/values.yaml
WP_DIGEST="$(sed -n 's/^  digest: //p' "${OVERLAY}")"
if [ "$(grep -c '^  digest: ' "${OVERLAY}")" != 1 ] || ! printf '%s\n' "${WP_DIGEST}" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
  echo "No valid WordPress digest in the staging overlay: summaries not cleared"
else
  kubectl -n wordpress-staging delete job burst-posts-reset --ignore-not-found
  sed -e "s/IMAGE_DIGEST/${WP_DIGEST}/" -e 's/ACTION/reset/g' perf/ai-burst/posts-job.yaml | kubectl create -f -
  kubectl -n wordpress-staging wait --for=condition=complete --timeout=10m job/burst-posts-reset
fi
```

Expected: `job.batch/burst-posts-reset condition met`; its log ends `Success: Summaries cleared on 500 burst-test posts.` If it prints `No valid WordPress digest in the staging overlay: summaries not cleared`, go back to the digest check above.

## Clean-up

After the last run, remove the posts, the tag, the ConfigMaps, the network policies and the Jobs. Only the delete Job needs WordPress's digest, so only it waits on the digest check; everything else is removed whether the digest passes or not. The delete Job's branch applies `perf/ai-burst` first (`unchanged` when it is still there), so the block can be run again once the overlay is fixed, after the rest is gone:

```bash
OVERLAY=apps/wordpress/overlays/onprem-staging/values.yaml
WP_DIGEST="$(sed -n 's/^  digest: //p' "${OVERLAY}")"
if [ "$(grep -c '^  digest: ' "${OVERLAY}")" != 1 ] || ! printf '%s\n' "${WP_DIGEST}" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
  echo "No valid WordPress digest in the staging overlay: the burst-test posts and tag are not deleted"
else
  kubectl apply -k perf/ai-burst
  sed -e "s/IMAGE_DIGEST/${WP_DIGEST}/" -e 's/ACTION/delete/g' perf/ai-burst/posts-job.yaml | kubectl create -f -
  kubectl -n wordpress-staging wait --for=condition=complete --timeout=20m job/burst-posts-delete
fi
kubectl -n wordpress-staging delete jobs -l 'app.kubernetes.io/name in (burst-posts,burst-send)'
kubectl delete -k perf/ai-burst --ignore-not-found
kubectl -n wordpress-staging delete configmap burst-ids --ignore-not-found
rm -f "${XDG_RUNTIME_DIR}/burst-ids.txt"
```

Expected: the ConfigMap `burst-posts` and the three network policies `unchanged`, `job.batch/burst-posts-delete created`, then `job.batch/burst-posts-delete condition met`, and the delete Job's log ends `Success: 500 burst-test posts and the burst-test tag deleted.`; then the Jobs, the ConfigMap `burst-posts`, the three network policies and the ConfigMap `burst-ids` deleted. If it prints `No valid WordPress digest in the staging overlay: the burst-test posts and tag are not deleted`, the rest is still deleted but the 500 posts and the tag stay in staging: fix the overlay as the digest check above describes, then run this block again; on that run the ConfigMap `burst-posts` and the network policies are `created` again and deleted again, and the lines for the ConfigMap `burst-ids` and the Jobs print nothing or `No resources found`.

## Network flows

`networkpolicy.yaml` gives the two Jobs their rules (I2-11 in the [Phase 2 improvements list](https://docs.russetleaf.dev/phase-2-ai-mlops/improvements/)), in the form of Phase 1 step 6.3's per-component `CiliumNetworkPolicy`s, such as the database backup Job's and the rotation job's:

- **`burst-posts`:** out, DNS through kube-dns with Cilium's DNS rule, and the staging database's members (the operator's labels `app.kubernetes.io/name: mariadb` and `app.kubernetes.io/instance: mariadb`) on 3306, as the staging scrub's Job reaches them; nothing comes in.
- **`burst-send`:** out, DNS as above, and SQS at `sqs.us-east-1.amazonaws.com`, the endpoint `perf/burst.py`'s client uses for the Region `us-east-1`, on 443; nothing comes in. The send-only key is used directly, so no STS endpoint is needed.
- **`burst-posts-mariadb`:** the database's side of the first flow: the staging members admit `burst-posts` on 3306, so that a policy in `wordpress-staging` listing the database's clients does not drop the posts Job. It only adds an allow, and never denies anything on its own.

Like step 6.3's policies at their rollout stage (Phase 1 spec 6.3, decision 1A), each has `enableDefaultDeny` off in both directions, so nothing is dropped yet; the pull request that removes those lines from step 6.3's policies removes them here too. `kubectl apply -k perf/ai-burst` creates the policies with the script's ConfigMap, and `kubectl delete -k perf/ai-burst` removes them at the clean-up.
