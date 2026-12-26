# platform/external-secrets: External Secrets and its AWS store

The External Secrets Operator syncs the secrets that come from outside the cluster, from AWS Secrets Manager in `russetleaf-onprem`, into Kubernetes Secrets ([Phase 1 step 4.2](https://docs.russetleaf.dev/specs/phase-1/4.2-secrets-and-certificates/), [ADR 1050](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1050-secrets-manager-and-external-secrets/)). Two Applications install it:

- `external-secrets` (`bootstrap/onprem/external-secrets.yaml`, wave -3): the chart `external-secrets` from `https://charts.external-secrets.io`, with its values in `overlays/onprem/values.yaml`;
- `external-secrets-aws` (`bootstrap/onprem/external-secrets-aws.yaml`, wave 1): the `ClusterSecretStore` `external-secrets-aws`, in `platform/external-secrets-aws/overlays/onprem/`, synced after every other Application, so External Secrets' CRDs and webhook, which validates the store, are healthy by then. Until its Secret exists only this Application is `Degraded`, and nothing else waits for it. An Application whose `ExternalSecret`s use the store goes in wave 2 or later ([bootstrap README](../../bootstrap/onprem/README.md)).

The store reads Secrets Manager in `us-east-1` with the access key of the IAM user `rl-onprem-cluster/rl-onprem-external-secrets`, which may read the secrets named `rl/onprem/*` except External Secrets' own, `rl/onprem/external-secrets/*`, which its policy denies, so no `ExternalSecret` can copy the store's key (`russetleaf-infra/envs/onprem/iam.tf`, step 2.3). The key is the cluster's one static AWS credential until keyless access replaces it (step 9.1). It is in the Kubernetes Secret `external-secrets-aws-key` in `external-secrets` (keys `access-key` and `secret-access-key`), which Argo CD does not manage: the operator creates it once per cluster, as below, and the `platform` project's orphaned-resource warnings ignore it.

## Using the store

- **The namespace opts in:** only `ExternalSecret`s in a namespace labeled `russetleaf.dev/external-secrets: "true"` may use the store. In any other namespace the `ExternalSecret` stays `SecretSyncedError`, and a line of the controller's log contains `using cluster store "external-secrets-aws" is not allowed from namespace "<namespace>": denied by spec.condition`, wrapped as `error processing spec.data[0] (key: <remote key>), err: <message>`, with its quotation marks possibly escaped as `\"` in the log's JSON; searching for `denied by spec.condition` finds it either way.
- **The remote key** is the secret's full name in Secrets Manager, `rl/onprem/<namespace>/<name>` ([naming standard](https://docs.russetleaf.dev/standards/naming/)), created in `russetleaf-infra/envs/onprem/secrets.tf`.
- **The refresh interval** is set on each `ExternalSecret`: `1h`, and `1m` only for a test. Secrets already synced keep their values while AWS or the store is unavailable.

## The bootstrap secret

The key is created by OpenTofu in `russetleaf-infra/envs/onprem` (`aws_iam_access_key.cluster["external-secrets"]`) and written by the same apply to the Secrets Manager secret `rl/onprem/external-secrets/aws-access-key`, as JSON with the fields `access_key_id` and `secret_access_key`. The commands below pipe it from there into the Kubernetes Secret, so it never reaches a file, the screen or a command line. Create the Secret after `envs/onprem` has been applied, before the `external-secrets-aws` Application's first sync; if Argo CD syncs it first, that Application shows `Degraded` until the Secret exists, and nothing else waits for it.

Run the steps in the operator's own terminal, with the operator's kubeconfig (`~/.kube/config`), never in a coding agent's session, and with the WireGuard tunnel to the server network up:

```bash
nmcli connection up rl-onprem-vpn
```

Expected: `Connection successfully activated`.

### Step 1: Sign in to AWS

If `aws sts get-caller-identity --profile rl-onprem-admin` fails, sign in: the command below opens the AWS access portal, `https://russetleaf.awsapps.com/start`, which asks, in the order it shows them, for the IAM Identity Center user's name and its password, both in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a touch of a YubiKey, its MFA device, and then, if it appears, an approval screen for a client whose name begins with `botocore-client-`, where the operator selects its allow button. The profile `rl-onprem-admin` is the account `russetleaf-onprem` with the permission set `admin`.

```bash
aws sso login --sso-session russetleaf
```

Expected: `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`.

### Step 2: Check the starting state

These commands change nothing:

```bash
aws sts get-caller-identity --profile rl-onprem-admin --query Arn --output text | sed -E 's/::[0-9]{12}:/::<account>:/'
aws secretsmanager describe-secret --profile rl-onprem-admin --region us-east-1 \
  --secret-id rl/onprem/external-secrets/aws-access-key --query Name --output text
kubectl get namespace external-secrets
kubectl -n external-secrets get secret external-secrets-aws-key
```

Expected:

- `arn:aws:sts::<account>:assumed-role/AWSReservedSSO_admin_<suffix>/<session name>`;
- `rl/onprem/external-secrets/aws-access-key`;
- the namespace `external-secrets` `Active`, or `Error from server (NotFound)` on a cluster where Argo CD has not created it yet;
- `Error from server (NotFound): secrets "external-secrets-aws-key" not found`.

If the Secret already exists, stop: a Secret in use is replaced only by the credential leak runbook's steps for this key ([External Secrets bootstrap key](https://docs.russetleaf.dev/runbooks/credential-leak/#external-secrets-bootstrap-key)). If `describe-secret` fails with `ResourceNotFoundException`, `envs/onprem` has not been applied yet: apply it first.

### Step 3: Create the secret

The namespace is applied server-side because Argo CD adopts it at the `external-secrets` Application's first sync and sets its labels through `managedNamespaceMetadata`; for that case Argo CD's documentation says the namespace should first be "upgrade[d] … to server-side apply", since "Argo CD relies on `kubectl`, which does not support managing client-side-applied resources with server-side-applies":

```bash
kubectl create namespace external-secrets --dry-run=client -o yaml | kubectl apply --server-side -f -
key="$(aws secretsmanager get-secret-value --profile rl-onprem-admin --region us-east-1 \
  --secret-id rl/onprem/external-secrets/aws-access-key --query SecretString --output text)" \
  && [ -n "$(jq -r '.access_key_id // empty' <<<"${key}")" ] \
  && [ -n "$(jq -r '.secret_access_key // empty' <<<"${key}")" ] \
  && kubectl -n external-secrets create secret generic external-secrets-aws-key \
    --from-file=access-key=<(jq -j '.access_key_id' <<<"${key}") \
    --from-file=secret-access-key=<(jq -j '.secret_access_key' <<<"${key}") \
  && echo "Key saved" || echo "Key not saved"
unset key
```

Expected: `namespace/external-secrets serverside-applied`, `secret/external-secrets-aws-key created` and `Key saved`. `jq -j` writes each value without a newline, which AWS would refuse as part of the key.

### Step 4: Check the secret

The key is read from the Secret into a child shell's environment and used once to ask AWS who it belongs to, which needs no permission; only the user's name is shown:

```bash
kubectl -n external-secrets get secret external-secrets-aws-key -o json | jq -r '.data | keys | join(" ")'
(
  AWS_ACCESS_KEY_ID="$(kubectl -n external-secrets get secret external-secrets-aws-key -o jsonpath='{.data.access-key}' | base64 -d)"
  AWS_SECRET_ACCESS_KEY="$(kubectl -n external-secrets get secret external-secrets-aws-key -o jsonpath='{.data.secret-access-key}' | base64 -d)"
  export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
  unset AWS_PROFILE AWS_SESSION_TOKEN
  aws sts get-caller-identity --region us-east-1 --query Arn --output text 2>&1 | sed -E 's/::[0-9]{12}:/::<account>:/'
)
```

Expected: `access-key secret-access-key`, then `arn:aws:iam::<account>:user/rl-onprem-cluster/rl-onprem-external-secrets`.

Once Argo CD has synced `external-secrets-aws`:

```bash
kubectl get clustersecretstore external-secrets-aws
```

Expected: `STATUS` `Valid` and `READY` `True`. With a static key the store's own check only reads the Secret and does not call AWS, so `Valid` shows that the Secret is complete, not that AWS accepts the key; Step 4's `sts` call, and an `ExternalSecret` that syncs, show that.

## Testing the store

The test of step 4.2's acceptance criteria, also run after a rebuild: an `ExternalSecret` with a one-minute refresh interval syncs a test entry, follows a change to it, and is refused in a namespace without the label; and an `ExternalSecret` that names the store's own key is refused by its IAM policy. Everything it creates is deleted at its end. Names: the Secrets Manager secret `rl/onprem/external-secrets-test/refresh` (the naming standard's form for a cluster's test secret, `rl/<site>/<namespace>/<purpose>`, under `rl/onprem/`, the only names the store's key may read, except `rl/onprem/external-secrets/*`, its own entries), the namespaces `external-secrets-test` (labeled) and `external-secrets-unlabeled-test`, in each the `ExternalSecret` `refresh-test`, whose Secret is also `refresh-test`, and in `external-secrets-test` the `ExternalSecret` `own-key-test`, which names `rl/onprem/external-secrets/aws-access-key`. The values `first` and `second` are not secret, so the steps print them.

Signed in to AWS as in Step 1, with the tunnel up and the store `Valid`:

**Check first,** changing nothing:

```bash
aws secretsmanager describe-secret --profile rl-onprem-admin --region us-east-1 \
  --secret-id rl/onprem/external-secrets-test/refresh --query Name --output text
kubectl get namespace external-secrets-test external-secrets-unlabeled-test
kubectl get clustersecretstore external-secrets-aws
```

Expected: `ResourceNotFoundException`, `NotFound` for both namespaces, and the store `Valid` `True`. If the secret or a namespace exists, an earlier test was not cleaned up: run the clean-up below first.

**Create the test entry and the three `ExternalSecret`s:**

```bash
aws secretsmanager create-secret --profile rl-onprem-admin --region us-east-1 \
  --name rl/onprem/external-secrets-test/refresh --secret-string first \
  --description "Step 4.2 refresh test, deleted at the end of the test" \
  --tags Key=Project,Value=russetleaf Key=Site,Value=onprem Key=Env,Value=prod \
  --query Name --output text
kubectl apply -f - <<'EOF'
apiVersion: v1
kind: Namespace
metadata:
  name: external-secrets-test
  labels:
    russetleaf.dev/external-secrets: "true"
---
apiVersion: v1
kind: Namespace
metadata:
  name: external-secrets-unlabeled-test
---
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: refresh-test
  namespace: external-secrets-test
spec:
  refreshInterval: 1m
  secretStoreRef:
    kind: ClusterSecretStore
    name: external-secrets-aws
  target:
    name: refresh-test
  data:
    - secretKey: value
      remoteRef:
        key: rl/onprem/external-secrets-test/refresh
---
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: refresh-test
  namespace: external-secrets-unlabeled-test
spec:
  refreshInterval: 1m
  secretStoreRef:
    kind: ClusterSecretStore
    name: external-secrets-aws
  target:
    name: refresh-test
  data:
    - secretKey: value
      remoteRef:
        key: rl/onprem/external-secrets-test/refresh
---
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: own-key-test
  namespace: external-secrets-test
spec:
  refreshInterval: 1m
  secretStoreRef:
    kind: ClusterSecretStore
    name: external-secrets-aws
  target:
    name: own-key-test
  data:
    - secretKey: value
      remoteRef:
        key: rl/onprem/external-secrets/aws-access-key
EOF
kubectl -n external-secrets-test wait externalsecret/refresh-test --for=condition=Ready --timeout=120s
kubectl -n external-secrets-test get secret refresh-test -o jsonpath='{.data.value}' | base64 -d; echo
```

Expected: `rl/onprem/external-secrets-test/refresh`; the two namespaces and three `ExternalSecret`s `created`; `externalsecret.external-secrets.io/refresh-test condition met`; and `first`.

**The unlabeled namespace is refused:**

```bash
kubectl -n external-secrets-unlabeled-test get externalsecret refresh-test
kubectl -n external-secrets-unlabeled-test get secret refresh-test
kubectl -n external-secrets logs deployment/external-secrets --since=10m | grep -c 'denied by spec.condition'
```

Expected: the `ExternalSecret` with `STATUS` `SecretSyncedError` and `READY` `False`; `Error from server (NotFound)` for its Secret; and a count of 1 or more.

**The store's own key is refused** by the IAM policy's deny on `rl/onprem/external-secrets/*`, even from the labeled namespace:

```bash
kubectl -n external-secrets-test get externalsecret own-key-test
kubectl -n external-secrets-test get secret own-key-test
kubectl -n external-secrets logs deployment/external-secrets --since=10m | grep 'own-key-test' | grep -c 'AccessDenied'
```

Expected: the `ExternalSecret` with `STATUS` `SecretSyncedError` and `READY` `False`, and `Error from server (NotFound)` for its Secret, which are the test; the count of that `ExternalSecret`'s log lines naming `AccessDenied`, 1 or more, shows the reason, AWS's `AccessDeniedException`. If the `ExternalSecret` shows `SecretSynced`, the deny is missing: delete the test namespace at once with `kubectl delete namespace external-secrets-test`, which removes the `ExternalSecret` and its Secret together (deleting only the Secret lets External Secrets create it again), finish the clean-up, and replace the key as the credential leak runbook says, since it has been copied into another namespace.

**Change the value,** and wait for the Secret to follow it, for at most 90 seconds:

```bash
aws secretsmanager put-secret-value --profile rl-onprem-admin --region us-east-1 \
  --secret-id rl/onprem/external-secrets-test/refresh --secret-string second --query Name --output text
v=""
for i in $(seq 1 18); do
  v="$(kubectl -n external-secrets-test get secret refresh-test -o jsonpath='{.data.value}' | base64 -d)"
  [ "${v}" = second ] && { echo "Updated within $((i * 5)) s"; break; }
  sleep 5
done
[ "${v}" = second ] || echo "Not updated within 90 s"
unset v i
```

Expected: the secret's name, then `Updated within <n> s` with `<n>` at most 65: the one-minute refresh interval and the time a sync takes.

**Clean up:**

```bash
kubectl delete namespace external-secrets-test external-secrets-unlabeled-test
aws secretsmanager delete-secret --profile rl-onprem-admin --region us-east-1 \
  --secret-id rl/onprem/external-secrets-test/refresh --force-delete-without-recovery --query Name --output text
```

Expected: `namespace "external-secrets-test" deleted` and the same for `external-secrets-unlabeled-test`, then the secret's name. Without a recovery window the secret cannot be restored, and Secrets Manager deletes it "with an asynchronous background process, so there might be a short delay before the secret is permanently deleted"; a test run straight after this one may see its first step's `describe-secret` still find the name, and waits a minute.

## Replacing the key

The key is rotated every 90 days ([ADR 1061](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1061-credential-rotation/)) and revoked at once if it may have leaked, both by the credential leak runbook's steps for it ([External Secrets bootstrap key](https://docs.russetleaf.dev/runbooks/credential-leak/#external-secrets-bootstrap-key)): OpenTofu replaces the key and the Secrets Manager secret, and the Kubernetes Secret is replaced from Secrets Manager the same way as Step 3 creates it. Between the old key's end and the new Secret, `ExternalSecret`s cannot refresh, and the Secrets they made keep their values.

## References

- External Secrets: ["AWS Secrets Manager"](https://external-secrets.io/latest/provider/aws-secrets-manager/) (the static key's `accessKeyIDSecretRef` and `secretAccessKeySecretRef`, each with its `namespace` in a `ClusterSecretStore`) and ["ClusterSecretStore"](https://external-secrets.io/latest/api/clustersecretstore/) (`conditions`: "Conditions about namespaces in which the ClusterSecretStore is usable for ExternalSecrets"), checked 2026-12-26 against the CRDs of chart 2.15.0
- External Secrets source, v2.15.0: `pkg/controllers/secretstore/client_manager.go` (the message for a namespace the conditions refuse) and `providers/v1/aws/secretsmanager/secretsmanager.go` (`Validate` only retrieves the static credentials), checked 2026-12-26
- AWS CLI: ["Configuring IAM Identity Center authentication with the AWS CLI"](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html) ("The sign in process might prompt you to allow the AWS CLI access to your data"), checked 2026-12-26
- AWS CLI: ["get-secret-value"](https://docs.aws.amazon.com/cli/latest/reference/secretsmanager/get-secret-value.html), ["create-secret"](https://docs.aws.amazon.com/cli/latest/reference/secretsmanager/create-secret.html), ["put-secret-value"](https://docs.aws.amazon.com/cli/latest/reference/secretsmanager/put-secret-value.html), ["delete-secret"](https://docs.aws.amazon.com/cli/latest/reference/secretsmanager/delete-secret.html) and ["get-caller-identity"](https://docs.aws.amazon.com/cli/latest/reference/sts/get-caller-identity.html), checked 2026-12-26
- Argo CD: ["Sync Options"](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-options/) (namespace metadata: "In the case where Argo CD is "adopting" an existing namespace which already has metadata set on it, you should first upgrade the resource to server-side apply"), checked 2026-12-26
