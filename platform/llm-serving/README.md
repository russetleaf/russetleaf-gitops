# `platform/llm-serving`: llama.cpp's model server

llama.cpp's OpenAI-compatible server, the CPU build, on `rl-onprem-cp02` only ([Phase 2 step 3.1](https://docs.russetleaf.dev/specs/phase-2/3.1-llama-cpp/); [ADR 2003](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2003-self-hosted-model-on-cp02/)): one replica loading SmolLM3-3B at Q4_K_M (step 1.1, decision 2, answered A on 2026-12-29) from its volume, which an init container fills from the model mirror bucket after checking the file's SHA-256.

## Draft status

This folder is a draft built ahead of the step. **No Application syncs it:** `bootstrap/onprem/llm-serving.yaml` and the AppProject `platform`'s destination for `llm-serving` are not added yet, and `tools/render_manifests.py`, which renders only the Applications in `bootstrap/onprem/`, does not include it. The step adds them once these are done:

- the operator answers the spec's decisions 2, 3 and 4 (below), and step 1.2's decision 7, which creates the init container's key;
- step 1.3 labels and taints `rl-onprem-cp02` (`workload=llm`, `dedicated=llm:NoSchedule`) and measures its memory;
- step 1.2 creates the mirror bucket, whose name replaces `rl-onprem-model-mirror-<suffix>` in `base/deployment.yaml`, and the model file is uploaded to it at the key `SmolLM3-Q4_K_M.gguf`, its file name in the Hugging Face repository;
- the Kyverno policy `restrict-image-registries` (Phase 1 step 6.1) lists `ghcr.io/ggml-org/llama.cpp`, which its allowed list does not yet hold; `docker.io/amazon/aws-cli`, the init container's image, is already listed.

Until then, the folder is checked by rendering it directly:

```bash
kustomize build platform/llm-serving/overlays/onprem > /tmp/llm-serving/llm-serving.yaml
kubeconform -strict -summary -skip CustomResourceDefinition -kubernetes-version 1.36.8 \
  -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/c8d113b36f975e6aa942b34a80a2074d242dea08/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  /tmp/llm-serving
checkov -d /tmp/llm-serving --framework kubernetes --compact
```

Checkov reports one finding, `CKV2_K8S_6` (no NetworkPolicy), which step 5.1 resolves with the namespace's network rules.

## What is here

- `base/namespace.yaml`: the namespace `llm-serving` at the `restricted` Pod Security level, with `env: prod`.
- `base/externalsecret.yaml`: the init container's read-only key for the mirror bucket (`rl/onprem/llm-serving/aws-model-mirror` in Secrets Manager, the IAM user `rl-onprem-llm-serving`), written as an AWS shared credentials file and mounted as a file.
- `base/pvc.yaml`: `llama-cpp-models`, 5Gi on `local-path`, room for the model file and the copy downloaded beside it before its check.
- `base/deployment.yaml`: `llama-cpp`, one replica with the `Recreate` strategy:
    - placement by `nodeSelector` `workload: llm` and a toleration for `dedicated=llm:NoSchedule`;
    - the init container `fetch-model`, which downloads the file only when it is missing or its SHA-256 differs from the pinned one, and fails if the download differs too, so a changed file is never loaded;
    - the server flags from the spec: `--ctx-size 4096`, `--parallel 1`, `--threads 2`, `--metrics`, port 8080;
    - start-up, readiness and liveness probes on `/health` (503 while the model loads, 200 once loaded), the start-up probe allowing 10 minutes;
    - every container as UID 65532 with a read-only root file system, no capabilities and the runtime's seccomp profile, and no service-account token.
- `base/service.yaml`: `llama-cpp`, ClusterIP, port 8080 named `http`.
- `base/servicemonitor.yaml`: the job `llama-cpp`, which step 3.2's alert `LlamaCppDown` selects.
- The images, pinned by tag and digest in `base/kustomization.yaml`: llama.cpp's `server-v1.2.0` (the release GitHub marks as latest on 2026-12-29), which Renovate updates only to later `server-v<x>.<y>.<z>` tags (`renovate.json`), and `amazon/aws-cli` 2.44.0.

## Pending decisions

Each is marked `PENDING` in the manifests, with values set to the spec's recommended option:

- **Decision 2, what is done if the model does not fit in `rl-onprem-cp02`'s memory:** option A, add memory to the node, which keeps SmolLM3-3B at Q4_K_M. Options B and C change the model file, its key and its SHA-256 in `base/deployment.yaml`.
- **Decision 3, llama.cpp's CPU limit:** option A, a request and limit of 1.5 CPU with `--threads 2`.
- **Decision 4, whether the pod runs in a user namespace (`hostUsers: false`),** a container-isolation control ([ADR 1032](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1032-defense-in-depth/)), in the [spec's decisions](https://github.com/russetleaf/russetleaf-docs/blob/main/docs/specs/phase-2/3.1-llama-cpp.md#decisions): the spec recommends option A, `hostUsers: false` once Phase 1 step 5.2's user-namespace test passes on the nodes, only if Phase 1 step 6.5's decision 1 places gVisor on `rl-onprem-cp02`, which raises `user.max_user_namespaces` there anyway; otherwise option B, the line left unset, until step 6.5's decisions are answered, since A alone would raise the limit on a control-plane node for this one pod. That is a departure from the Kernel Self Protection Project's recommended `user.max_user_namespaces = 0`, and on which nodes the limit is raised is the [step 6.5 spec](https://github.com/russetleaf/russetleaf-docs/blob/main/docs/specs/phase-1/6.5-gvisor.md)'s decision 3, pending the operator. The line is left out meanwhile, since the nodes keep `user.max_user_namespaces` at `0` and the pod could not start with it; the `PENDING` comment is on the pod spec in `base/deployment.yaml`.

The memory request and limit, 2560Mi, are a starting value from the model's 2.07 GiB at a 4k context; the step replaces them with the measured resident size after a summary at full context, plus about 10%.

## Choices made in the draft

Each follows the spec or a precedent in this repo, and the step may change it:

- `app.kubernetes.io/part-of: llm-serving`, the component's name, as Kyverno's `require-labels` asks.
- The object key, the file name the Hugging Face repository gives, at the top of the bucket, so a later model sits beside it under its own name.
- The ServiceMonitor in this folder rather than in `platform/monitoring/base/servicemonitors.yaml`, since the spec places it here and Prometheus reads ServiceMonitors from every namespace.
- `hostUsers: false` is not set: **PENDING the operator, decision 4** (above: A only with gVisor on `rl-onprem-cp02`, otherwise B until step 6.5's decisions, including its decision 3 on the KSPP departure, are answered). Kyverno's `pod-host-users` asks for it only in application namespaces, and `llm-serving` is a platform namespace, but whether a platform pod that handles outside content runs without a user namespace is a security control's decision, not a build choice.

## To check when the step is built

- local-path-provisioner's helper pod, which creates the volume's folder, tolerates only `node.kubernetes.io/disk-pressure`; the first sync confirms that it runs on the tainted `rl-onprem-cp02` (it is bound to the node by name) and that the folder is writable by UID 65532.
- The `amazon/aws-cli` image provides `sha256sum`, which the init container's script uses.
