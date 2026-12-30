# `perf/`: the k6 load tests

The site's load tests (Phase 1 [step 5.9](https://docs.russetleaf.dev/specs/phase-1/5.9-performance-gate/); [ADR 1024](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1024-performance-and-stress-testing/)): k6 scripts with their thresholds in code, run inside the cluster by the k6 Operator ([`platform/k6-operator`](../platform/k6-operator/README.md)) against the public gateway, with the results written to Prometheus and shown on the Grafana dashboard **k6 load tests** (UID `rl-k6`, folder `Platform`). Argo CD never syncs this folder: each test is applied by hand, so no test starts on its own.

## What is here

- `scripts/`: the k6 scripts, built into one ConfigMap, `k6-scripts`, which the operator mounts at `/test`; the file names are flat, since a ConfigMap key cannot contain `/`:
    - `lib-common.js`: the target, the request parameters, the thresholds, the profiles and the end-of-test summary;
    - one script per journey: `home.js` (the front page), `posts.js` (one of the latest posts), `search.js` (WordPress's search), `rest-api.js` (the latest posts from the REST API) and `admin-sign-in.js` (staging only, off until step 5.8 provides the test identity provider);
    - `mix.js`: every journey at once, each at its share of the rate; the tests below run it.
- `base/`: the `TestRun` every test starts from, `k6-test`, with the scripts' ConfigMap.
- One folder per test, each renaming the `TestRun` and setting its environment:
    - `smoke/` (`k6-smoke`): staging, 1 virtual user for a minute, to find script errors before a larger test;
    - `load/` (`k6-load`): staging, the load profile for 15 minutes;
    - `baseline/` (`k6-baseline`): production (`russetleaf.dev`), the load profile for 15 minutes, in the maintenance window, as a change under [ADR 1063](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1063-change-management/).

## How the tests reach the site

Every request goes to the gateway's Service, `cilium-gateway-ingress-public` in `ingress`, with the site's `Host` header, so no test goes through Cloudflare or its WAF. Each request also sends `X-Forwarded-Proto: https`, as Cloudflare's tunnel does, and redirects are never followed: the site redirects to its public `https://` address, and following one would send the test out through Cloudflare.

## Thresholds, profiles and the summary

- **Thresholds,** from the design: 95th-percentile latency under 1 second (`http_req_duration: p(95)<1000`) and errors under 1% (`http_req_failed: rate<0.01`), for the whole run and for each journey, and over 99% of checks passed. A failed threshold makes k6 exit with a non-zero code.
- **Smoke profile** (`PROFILE=smoke`): one virtual user per journey for `DURATION` (1 minute by default), with a second's pause after each request.
- **Load profile** (`PROFILE=load`): an open model at a constant arrival rate, 5 page views a second across the journeys (120 a minute each for the home page and posts, 30 each for search and the REST API, `RATES_PER_MINUTE` in `lib-common.js`), for `DURATION` (15 minutes by default; 3 minutes for a regression-gate run).
- **Summary:** at the end of a run, the runner's log has one line starting with `RL_K6_SUMMARY` and the run's figures as JSON (the whole run's and each journey's 95th-percentile and median latency in milliseconds and error rate, and whether the thresholds passed), followed by the same figures as text.
- **Results in Prometheus:** k6's remote-write output, with the 95th percentile, the median and the maximum of each trend (`K6_PROMETHEUS_RW_TREND_STATS=p(95),med,max`, so `k6_http_req_duration_p95`, `_med` and `_max`, in seconds), every series tagged with the run's `testid`.

**The rate is an assumption** (spec 5.9, decision 2 A, decided by the agent and open to the operator's review): russetleaf.dev has no traffic yet, so 5 page views a second, about 18,000 an hour, was chosen well above a new blog's traffic. The regression gate compares two versions at the same rate, so its verdict holds even when the rate is not realistic. A month after go-live, the rate is reset from Cloudflare's analytics (the peak hour's requests to HTML pages) and the baseline is run again.

## Running a test by hand

From the workstation with the WireGuard tunnel up and a kubeconfig with `platform-admin` (step 4.7's `operator` role cannot create the Jobs a `TestRun` starts). Before a run, check that no other test is under way (`kubectl -n k6-operator get testruns` lists none) and, for a test on staging, that no `staging-test` workflow is running.

Each run has its own test ID, `<purpose>-<version>-<run>` (for example `load-6.9.1-1`), set in place of the folder's default (`smoke-manual`, `load-manual` or `baseline-manual`) when the test is applied. For the smoke test:

```bash
kubectl kustomize perf/smoke | sed 's/value: smoke-manual$/value: smoke-6.9.1-1/' | kubectl apply -f -
kubectl -n k6-operator get testrun k6-smoke -w
```

Expected: `configmap/k6-scripts` and `testrun.k6.io/k6-smoke` created; the `TestRun`'s stage moves through `initialization`, `initialized`, `created` and `started` to `finished` after about a minute (Ctrl+C ends the watch). Then read the summary from the runner's log, and delete the `TestRun`, which removes its Jobs and pods:

```bash
kubectl -n k6-operator logs job/k6-smoke-1 | grep '^RL_K6_SUMMARY'
kubectl -n k6-operator delete testrun k6-smoke
```

Expected: one `RL_K6_SUMMARY` line whose `thresholds_passed` is `true`, then `testrun.k6.io "k6-smoke" deleted`. The run's figures stay in Prometheus, on the `rl-k6` dashboard under its test ID.

**To stop a test at once,** delete its `TestRun`: `kubectl -n k6-operator delete testrun <name>`.

## Checks in CI

The `manifests` job runs `k6 inspect` on each script in the smoke and load profiles, which initializes it and prints its options without running an iteration, and renders each test folder beside the Applications, so `kubeconform` and Checkov check the `TestRun`s and the ConfigMap. The k6 version CI runs (`.mise.toml`) and the image the `TestRun`s run move together in Renovate's `k6` group.
