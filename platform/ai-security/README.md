# `platform/ai-security`: the AI components' network policies, Falco rules and token allow-list

Phase 2 [step 5.1](https://docs.russetleaf.dev/phase-2-ai-mlops/plan/#step-51-security-for-the-ai-components), built ahead of the step from its [spec](https://docs.russetleaf.dev/specs/phase-2/5.1-ai-security/): the CiliumNetworkPolicies of the Phase 2 design's network policies table for the summarizer and llama.cpp, with the layer-7 rule to WordPress; the Falco process allow-lists of the three AI workloads and the rule for unexpected outbound connections from `rl-onprem-cp02`; and KEDA's entries for Kyverno's service-account token allow-list.

**Draft:** no Application syncs this folder, and no Falco loads its rules. The workloads it protects are drafts too: the LiteLLM gateway (step 2.2, `platform/llm-gateway/`), llama.cpp (step 3.1, `platform/llm-serving/`) and the summarizer (step 2.4, `apps/post-summarizer/`), as are the controls it extends: Falco (Phase 1 step 7.1), Kyverno's token policy (Phase 1 step 6.1) and the network policies' baseline (Phase 1 step 6.3). The folder is a staging place: on the build, each file moves to the folder the table below names, and this folder is removed.

Decision 1 of the spec (whether llama.cpp runs under gVisor) is pending the operator and is not built here; neither are the spec's Kyverno image verification entry, the Pod Security labels and quotas, the model hash check (already in step 3.1's init container), nor the governance updates, which go in the build's pull request.

## What is here, and where it goes

| File | What it holds | Moves to on the build |
|---|---|---|
| `base/networkpolicy-post-summarizer.yaml` | `CiliumNetworkPolicy` `post-summarizer`: in, Prometheus; out, DNS, `sqs.us-east-1.amazonaws.com` on 443, the gateway's port 4000, and WordPress's port 8080 at layer 7 (`GET` and `POST` on `/wp-json/.*` only) | `apps/post-summarizer/base/networkpolicy.yaml` |
| `base/networkpolicy-wordpress.yaml` | `CiliumNetworkPolicy` `wordpress-post-summarizer`: WordPress's web pods admit port 8080 from the summarizer's namespace, beside the chart's own policy | `apps/wordpress/base/` |
| `base/networkpolicy-llm-serving.yaml` | `CiliumNetworkPolicy` `llama-cpp`: in, port 8080 from the gateway and Prometheus; out, DNS and the model mirror bucket on 443 | `platform/llm-serving/base/networkpolicy.yaml` |
| `falco-rules/01-ai-workloads.yaml` | The macros naming the three workloads' pods and containers | `platform/falco/base/falco-rules/`, and the ConfigMap `falco-custom-rules` |
| `falco-rules/ai-allow-lists.yaml` | The allow-lists: Python for the summarizer; `litellm`, Python, the entrypoint and the database migration tool of Prisma for the gateway; `llama-server` for llama.cpp; `aws`, `sha256sum`, `rm` and `mv` for its init container | as above |
| `falco-rules/ai-shell.yaml` | A shell in any of the three workloads' pods, other than the two their images run by design | as above |
| `falco-rules/llm-node-outbound.yaml` | `Unexpected outbound connection from rl-onprem-cp02`, with the init container, the evaluation runners and `falcoctl` expected | as above |
| `token-allow-list.yaml` | KEDA's three ServiceAccounts, `keda/keda-metrics-server`, `keda/keda-operator` and `keda/keda-webhook`, with their reasons | the list `callsTheApi` in `platform/kyverno-policies/base/project/pod-service-account-token.yaml` |

The gateway's own policy is in step 2.2's `platform/llm-gateway/base/networkpolicy.yaml` (its inbound callers and Bedrock); its egress to llama.cpp is step 3.2's, whose spec adds "the network rule letting the gateway reach `llm-serving` if step 5.1's policies already exist". The rule it adds to the policy `llm-gateway`:

```yaml
- toEndpoints:
    - matchLabels:
        k8s:io.kubernetes.pod.namespace: llm-serving
        app.kubernetes.io/name: llama-cpp
  toPorts:
    - ports:
        - port: "8080"
          protocol: TCP
```

## Pending

Each point is marked `PENDING` in its file:

- step 2.4's decision 3: whether step 2.4 writes a first layer 3 and 4 policy `post-summarizer` that this one replaces;
- step 2.4: the summarizer's metrics port (Prometheus's rule has no port until then), and the name of its image's entrypoint if it is a console script rather than Python itself;
- step 2.3's decision 1: the write-back's route, which is under `/wp-json/` in every option, so the layer-7 rule holds whichever is chosen;
- step 1.2's output: the model mirror bucket's suffix, which replaces the two `matchPattern`s by `matchName`s;
- the operator, step 5.1 spec decision 2: the summarizer's and the gateway's traces, which the policies give no egress to Alloy's OTLP receiver (`logging-host`, port 4318), so their spans are dropped until it is answered (option A, recommended, adds that egress);
- the operator, step 5.1 spec decision 3: how the gVisor pods on `rl-onprem-cp02` are watched, which the node's Falco cannot see into, so the outbound rule's exception for the evaluation runners never fires while they run under gVisor (option A, recommended, accepts and documents the gap with compensating controls);
- the operator, step 5.1 spec decision 4: the name `wordpress-post-summarizer`, a second policy on a component the naming standard does not cover (proposed rule: `<component>-<peer>`);
- the operator, step 5.1 spec decision 5: llama.cpp's server container shares the pod's egress to the model bucket, since a network policy applies to the whole pod, a departure from the spec ("llama.cpp's server nothing outbound") and from the design's table ("init container" only); until it is answered, the server is held to "nothing outbound" by Falco's outbound rule, which alerts on any connection from it, and by the bucket's read-only key (option A keeps the policy as a controlled deviation; option B, recommended, moves the download to a separate Job, and the policy then allows no egress);
- the operator, step 5.1 spec decision 6: the outbound rule's exception for the evaluation runners admits any address on 443, where the spec names GitHub's documented addresses (option C, recommended, removes the line while the runners run under gVisor);
- the operator, step 5.1 spec decision 7: the outbound rule's exception for `falcoctl`, which the spec does not list (option A, recommended, keeps it while step 7.1's decision 2 keeps `falcoctl`);
- the operator, step 5.1 spec decision 8: `post-summarizer` selects every pod of its namespace (`endpointSelector: {}`), and Falco watches it by namespace, since the summarizer's chart, with its labels and container names, is not yet written; any pod later placed in the namespace would get its egress (option B, recommended, selects the chart's label and adds a namespace-wide default deny);
- the operator, step 5.1 spec decision 9: the layer-7 rule sits on the summarizer's egress, and WordPress's side admits the summarizer at layer 4 only, on the reasoning that a layer-7 rule on WordPress's port 8080 would proxy the site's visitors too, which Cilium's documentation does not confirm (option A, recommended, keeps it, with a test on the kind cluster of the rule on WordPress's ingress);
- the operator, step 5.1 spec decision 10: both S3 names for the model bucket (`<bucket>.s3.amazonaws.com` and `<bucket>.s3.us-east-1.amazonaws.com`), each matched by pattern, since which one the AWS CLI uses in `us-east-1` depends on its endpoint setting; first recorded as the agent's choice, it sets the reach of a network control (option B, recommended, keeps one Regional name by `matchName`, with the init container's AWS CLI held to it);
- the operator, step 5.1 spec decision 11: the outbound rule matches attempts, not only connections made (Falco's macro `outbound` without its clause keeping only successful or in-progress connections, so a blocking connection that Cilium drops still raises it; its expected connections are named by container and port, since S3's and GitHub's addresses change and a Falco condition cannot follow DNS names, and the network policies hold each container to its names); first recorded as the agent's choice, it sets what the detection sees (option A, recommended, keeps it as built);
- step 2.1's decision 2: whether KEDA's token entries are step 2.1's or this step's;
- the build: the first restart's events for the allow-lists, and the node's first day of events for the outbound rule, read before either is trusted.

## Choices made in this draft

- **One staging folder** rather than files in the drafts' own folders, so the branch touches no other open pull request's files and renders on its own.
- **Priorities:** `WARNING` for the allow-lists and `ERROR` for a shell and for the outbound rule, as step 7.1's rules have them for a process and a shell; both reach `#rl-security`.
- **The gateway's egress to llama.cpp is left to step 3.2**, as its spec has it; its rule is given above.

## Checks

Run from the repository's root:

```bash
kustomize build platform/ai-security/overlays/onprem > /tmp/ai-security.yaml
kubeconform -strict -summary -skip CustomResourceDefinition -kubernetes-version 1.36.8 \
  -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/c8d113b36f975e6aa942b34a80a2074d242dea08/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  /tmp/ai-security.yaml
checkov -f /tmp/ai-security.yaml --framework kubernetes --compact
cd platform/ai-security/falco-rules && docker run --rm --network none --entrypoint /usr/bin/falco \
  -v "$PWD":/rules:ro \
  docker.io/falcosecurity/falco:0.45.2@sha256:1562a643953f938e02f47319b5214d93a235f11f646d60e9b8a516fd5a64698e \
  -V /etc/falco/falco_rules.yaml -V /rules/01-ai-workloads.yaml -V /rules/ai-allow-lists.yaml \
  -V /rules/ai-shell.yaml -V /rules/llm-node-outbound.yaml
```

Expected: kubeconform `Valid: 3, Invalid: 0, Errors: 0`; Checkov no failed checks (none of its Kubernetes checks applies to a `CiliumNetworkPolicy`); Falco `Ok` for each file, `01-ai-workloads.yaml` with warnings, since its macros are used only by the later files. Run on 2026-12-29 with these results, and with step 7.1's rule files loaded alongside, all `Ok`.

## References

- Phase 2 design: [network policies](https://docs.russetleaf.dev/phase-2-ai-mlops/design/#network-policies), [process allow-listing](https://docs.russetleaf.dev/phase-2-ai-mlops/design/#process-allow-listing) and [runtime security](https://docs.russetleaf.dev/phase-2-ai-mlops/design/#runtime-security-and-compliance-scanning)
- [ADR 1015](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1015-process-allow-listing/), [ADR 1017](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1017-intrusion-detection-and-prevention/) and [ADR 1031](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1031-kubernetes-component-hardening/)
- The images' configurations, read from their registries on 2026-12-29: `ghcr.io/berriai/litellm` v1.115.1 (ENTRYPOINT `/app/docker-entrypoint.sh`, and that script at the image's revision `e52bd401869cea105660e70d5232ea2a9219e33a`), `ghcr.io/ggml-org/llama.cpp` `server-v1.2.0` (ENTRYPOINT `/app/llama-server`) and `docker.io/amazon/aws-cli` 2.44.0 (ENTRYPOINT `/usr/local/bin/aws`)
- Falco 0.45.2: its image's `/etc/falco/falco_rules.yaml` (the macros `outbound`, `container` and the list `rfc_1918_addresses`) and `falco --list` (`evt.hostname`, `fd.sport`, `proc.aname`), and the Falco chart 9.2.2's `values.yaml` (`falcoHostnameEnv`) and `templates/_helpers.tpl` (the `falcoctl` container names), read 2026-12-29
- KEDA's chart 2.21.2, rendered with `helm template` on 2026-12-29 (its ServiceAccounts)
