# `platform/valkey`: WordPress's object cache

Valkey, the object cache WordPress uses from step 5.2 (Phase 1 [step 4.5](https://docs.russetleaf.dev/specs/phase-1/4.5-database-and-cache/), decision 2; [ADR 1047](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)): one instance from the Valkey project's chart `valkey` 1.1.1 (`https://valkey.io/valkey-helm/`), with no persistence, ACL users whose passwords are generated in the cluster, and `redis_exporter` as a sidecar. The Application `valkey` (wave 3) renders the chart with `overlays/onprem/values.yaml` and adds this folder's own objects, in the namespace `wordpress`.

## What is here

- `overlays/onprem/values.yaml`: the chart's values:
    - no persistence and no dump on disk (`save ""`), `maxmemory 192mb` with `allkeys-lru` eviction;
    - every container as UID 65532 within the restricted Pod Security profile;
    - the ACL users, their passwords from the Secret `valkey-users`;
    - unauthenticated probes (a `PING` answered `PONG` or `NOAUTH`);
    - the exporter signing in as `exporter`;
    - images by digest.
- `base/externalsecret.yaml`: the `Password` generator and the `ExternalSecret` `valkey-users` (keys `default`, `wordpress`, `exporter` and `admin`, 32 characters of letters, digits and `-_.`), with `refreshPolicy: OnChange`.
- `base/rules/valkey.yaml`: the alerts `ValkeyDown` and `ValkeyMemoryNearLimit`, with runbooks in `docs/runbooks/`.
- `tests/client-test.yaml`: a Valkey client for the acceptance tests, applied by hand.

## The ACL users

| User | Permissions | Used by |
|---|---|---|
| `default` | Off, no password, no commands | Nobody: a connection without a password can run nothing |
| `wordpress` | All keys, every command except the `dangerous` category, plus `FLUSHDB` (for `wp cache flush`) and `INFO` (read only; Redis Object Cache reads the server's version with it, step 5.1 decision 6A); no Pub/Sub channels | WordPress's object-cache plugin (step 5.2) |
| `exporter` | `redis_exporter`'s own ACL, with `CLIENT` narrowed to `CLIENT SETNAME` and `COMMANDLOG LEN` added; no keys | The `metrics` sidecar |
| `admin` | Everything | Recovery and forensics only |

The chart requires the `default` user among `auth.aclUsers` once any user is there, and writes each user as `user <name> on #<hash> <permissions>`. The `default` user's permissions therefore begin with `off resetpass`, which turns it off again and removes its hash; its key in `valkey-users` is generated and unused. The chart's init container hashes the passwords into the ACL file at every start, so new passwords take effect when the pod restarts. `ACL CAT dangerous` on the server lists what `wordpress` may not run; the acceptance tests check the commands that matter.

A change in Git to `valkey-users`'s labels, annotations or spec (the common labels in `base/kustomization.yaml` included) regenerates the passwords at the next sync, while Valkey and WordPress keep the old ones until they restart. Merge such a change together with a run of the rotation job straight after the sync ([`platform/secret-rotation/README.md`](../secret-rotation/README.md)); until then WordPress runs without its cache, slower but up. An Argo CD or External Secrets upgrade that changes the labels or annotations on `valkey-users` regenerates them the same way, so every pull request that upgrades either is followed by a run of the rotation job once it is synced.

## After the sync

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`, Expected: `Connection successfully activated`) and the operator's kubeconfig. They change nothing:

```bash
kubectl -n wordpress get externalsecret valkey-users
kubectl -n wordpress get secret valkey-users -o json | jq -r '.data | keys | join(" ")'
kubectl -n wordpress get pods -l app.kubernetes.io/name=valkey
kubectl -n wordpress logs deployment/valkey -c init | grep -c 'Using password from existing secret'
```

Expected: `SecretSynced`; `admin default exporter wordpress`; one pod `Running` with `READY` `2/2`; `4`, one line per user.

## Acceptance tests

**Check first,** changing nothing:

```bash
kubectl -n wordpress get pod valkey-client-test
```

Expected: `Error from server (NotFound)`. If it exists, delete it as at the end.

```bash
kubectl apply -f platform/valkey/tests/client-test.yaml
kubectl -n wordpress wait pod/valkey-client-test --for=condition=Ready --timeout=120s
```

Expected: `created`, then `condition met`.

**The `wordpress` user works, and is refused administrative commands:**

```bash
kubectl -n wordpress exec valkey-client-test -- sh -c \
  'export VALKEYCLI_AUTH="$(cat /etc/russetleaf/valkey-wordpress/password)"; h="-h valkey.wordpress.svc.cluster.local --user wordpress --no-auth-warning"
   valkey-cli $h ping; valkey-cli $h set rl-test 1; valkey-cli $h get rl-test; valkey-cli $h del rl-test
   valkey-cli $h info server | grep -c "^valkey_version:"
   valkey-cli $h config get "*"; valkey-cli $h acl list; valkey-cli $h client list'
```

Expected: `PONG`, `OK`, `1`, `1`, `1` (`INFO` is allowed), then three refusals, each `NOPERM` naming the user and the command (`config|get`, `acl|list`, `client|list`; DEBUG is not used here because Valkey refuses it as a protected command, `enable-debug-command no`, before the ACL is consulted).

**A connection without a password is refused:**

```bash
kubectl -n wordpress exec valkey-client-test -- valkey-cli -h valkey.wordpress.svc.cluster.local get rl-test
```

Expected: `NOAUTH Authentication required.` (or the server's equivalent refusal), and no value.

**The exporter's metrics arrive, signed in as `exporter`:**

```bash
kubectl -n wordpress logs deployment/valkey -c metrics --tail=20 | grep -c -i -E 'WRONGPASS|NOPERM|error' || true
kubectl get --raw '/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:http-web/proxy/api/v1/query?query=redis_up%7Bnamespace%3D%22wordpress%22%7D' \
  | grep -o '"value":\[[^]]*\]'
```

Expected: `0` errors in the exporter's log; then a value ending in `"1"`. The query goes through the API server's service proxy, since the Prometheus image has no `wget`. The Valkey dashboard (`rl-valkey`) in Grafana shows the instance.

**Clean up:**

```bash
kubectl delete -f platform/valkey/tests/client-test.yaml
```

Expected: the pod `valkey-client-test` deleted.

## References

- The Valkey project's chart `valkey` 1.1.1: its `values.yaml`, `templates/init_config.yaml` (the ACL file) and `templates/_helpers.tpl` (`valkey.validateAuthConfig`, `valkey.healthProbes`), checked 2026-12-26
- `redis_exporter` v1.88.0: [README](https://github.com/oliver006/redis_exporter/blob/v1.88.0/README.md) (the dedicated user's ACL) and `exporter/exporter.go` (the commands it sends), checked 2026-12-26
- Valkey: ["ACL"](https://valkey.io/topics/acl/) (rules applied left to right, `off`, `resetpass`, command categories), checked 2026-12-26
