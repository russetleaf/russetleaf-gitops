# Runbook: LlamaCppDown

- **Alert:** `LlamaCppDown`
- **Severity:** warning
- **Components:** llama.cpp's server (the `Deployment` `llama-cpp` in `llm-serving`, on `rl-onprem-cp02`), its init container that downloads the model file and checks its SHA-256, its PersistentVolumeClaim, the Service `llama-cpp` and its ServiceMonitor
- **Related decisions:** [ADR 2003](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2003-self-hosted-model-on-cp02/)

## Summary

Prometheus cannot scrape llama.cpp's server as the job `llama-cpp`, or finds no target, for 5 minutes. The LLM gateway's `summarizer` group keeps sending summaries to Bedrock, so readers see no change; what is lost is the fallback to the local model (`summarizer-local`) when Bedrock fails or throttles, and the canary's share of summaries.

## Symptoms

`LlamaCppDown` in `#rl-mlops`. On the LLM dashboard, the llama.cpp panels (tokens per second, requests processing and waiting) show no data, and the share of summaries per model shows Bedrock only.

## Impact

A missing fallback, not an outage: **SEV3**. It becomes a reader-visible problem only if Bedrock fails as well, which the summarizer's own alerts report.

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **The pod:**

    ```bash
    kubectl -n llm-serving get deployment llama-cpp
    kubectl -n llm-serving get pods -o wide
    ```

    **Expected:** the Deployment `READY` `1/1`, and one pod `Running`, `1/1` ready, on `rl-onprem-cp02`. `0/0` means the Deployment was scaled to 0 (Likely causes); `Pending` points to Check 2; `Init:Error` or `Init:CrashLoopBackOff` to Check 3; `CrashLoopBackOff` or a rising `RESTARTS` count to Check 4.

2. **The node:**

    ```bash
    kubectl get node rl-onprem-cp02
    kubectl -n llm-serving get events --sort-by=.lastTimestamp | tail -20
    ```

    **Expected:** the node `Ready`. A `NotReady` node is a node problem, not llama.cpp's: follow the node alerts and their runbooks. A `FailedScheduling` event naming `Insufficient memory` or `untolerated taint` means the pod cannot be placed: the node lacks the memory the pod requests, or the toleration for `dedicated=llm:NoSchedule` or the `nodeSelector` `workload: llm` was changed.

3. **The init container's SHA-256 check:**

    ```bash
    kubectl -n llm-serving logs deployment/llama-cpp --all-containers --tail=50
    ```

    **Expected:** the init container's lines end with the file present and its SHA-256 matching the one pinned in the manifest, then the server's start-up lines. A SHA-256 mismatch means the file in the mirror bucket differs from the pinned value, and the init container stopped before the file was loaded, as designed; a download error (`AccessDenied`, `NoSuchKey`, a timeout) means the bucket, its read-only credential or the network path.

4. **Memory kills:**

    ```bash
    kubectl -n llm-serving get pods -o jsonpath='{range .items[*]}{.metadata.name}{" "}{range .status.containerStatuses[*]}{.name}{"="}{.lastState.terminated.reason}{" "}{end}{"\n"}{end}'
    kubectl top node rl-onprem-cp02
    ```

    **Expected:** no `OOMKilled`, and the node's memory below about 85%. `OOMKilled` means the server used more than its memory limit (a longer context, a second slot or a larger model than the limit was set for).

5. **The target in Prometheus:** in Grafana, **Explore**, data source **Prometheus**, run `up{job="llama-cpp"}`.

    **Expected:** one series with the value `1` once the pod is ready. No series while the pod runs and is ready means the ServiceMonitor or the Service's labels or port name changed.

## Likely causes

- The Deployment scaled to 0 by hand (a test, or to free memory for etcd) and not scaled back.
- The pod killed for memory (`OOMKilled`), or the node short of memory so the pod stays `Pending`.
- The model file in the mirror bucket changed, or cannot be read, so the init container fails its check.
- A change to the manifests (the image, the server flags, the labels the ServiceMonitor selects).

## Fixes

- **Scaled to 0** (risk low, reversible, command): `kubectl -n llm-serving scale deployment/llama-cpp --replicas=1`, then `kubectl -n llm-serving rollout status deployment/llama-cpp --timeout=10m` (the model takes minutes to load). Record it in the incident thread; Argo CD restores the replica count from Git at its next sync in any case.

    **Expected:** `deployment.apps/llama-cpp scaled`; the rollout status ends `successfully rolled out`; Check 1 shows the pod `Running` and ready, Check 5 the value `1`, and the alert resolves.

- **Memory kills** (risk medium, reversible, Git): raise the memory limit only within the node's margin of about 1 GB free ([ADR 2003](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2003-self-hosted-model-on-cp02/)); if it does not fit, scale the Deployment to 0 and bring the memory question to the operator, since summaries still go to Bedrock.

    **Expected:** once Argo CD has applied the change, Check 4 shows no new `OOMKilled`, Check 1 the pod ready, and the alert resolves.

- **Model file mismatch or unreadable** (risk low, reversible, Git or a hand-off): never change the pinned SHA-256 to match an unknown file. Restore the original file to the mirror bucket from its source (the model's repository on Hugging Face, its SHA-256 compared with the value Hugging Face lists), or fix the bucket's read-only credential. Treat an unexplained change to the file as a possible supply-chain compromise and follow `supply-chain-compromise.md` once it exists.

    **Expected:** Check 3 shows the SHA-256 matching and the server starting; Check 1 the pod ready.

- **A bad change** (risk low, reversible, Git): revert it.

    **Expected:** once Argo CD has applied the revert, Check 1 shows the pod ready, Check 5 the value `1`, and the alert resolves.

## Escalation

None while Bedrock answers. If the summarizer's alerts fire as well, Bedrock is also failing: summaries stop, and the incident becomes SEV2 under [`incident-response.md`](incident-response.md).

## Related

The LLM dashboard in Grafana; the gateway's routing in `platform/llm-gateway/`; `rollback-models.md` once it exists.
