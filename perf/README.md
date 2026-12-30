# `perf/`: the k6 load tests

The site's load tests (Phase 1 [step 5.9](https://docs.russetleaf.dev/specs/phase-1/5.9-performance-gate/); [ADR 1024](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1024-performance-and-stress-testing/)): k6 scripts with their thresholds in code, run inside the cluster by the k6 Operator ([`platform/k6-operator`](../platform/k6-operator/README.md)) against the public gateway, with the results written to Prometheus and shown on the Grafana dashboard **k6 load tests** (UID `rl-k6`, folder `Platform`). Argo CD never syncs this folder: each test is applied by hand, so no test starts on its own.

## What is here

- `scripts/`: the k6 scripts, built into one ConfigMap, `k6-scripts`, which the operator mounts at `/test`; the file names are flat, since a ConfigMap key cannot contain `/`:
    - `lib-common.js`: the target, the request parameters, the thresholds, the profiles and the end-of-test summary;
    - one script per journey: `home.js` (the front page), `posts.js` (one of the latest posts), `search.js` (WordPress's search), `rest-api.js` (the latest posts from the REST API) and `admin-sign-in.js` (staging only, off until step 5.8 provides the test identity provider);
    - `mix.js`: every journey at once, each at its share of the rate; the smoke, load and baseline tests run it;
    - the stress tests of [step 7.12](https://docs.russetleaf.dev/specs/phase-1/7.12-stress-spike-soak/), each running the same journeys at the same shares: `spike.js`, `soak.js` and `breakpoint.js` ("Stress, spike and soak tests", below);
    - the EKS tests of Phase 3 [step 5.4](https://docs.russetleaf.dev/specs/phase-3/5.4-load-stress-and-spike-tests/), with the same journeys and shares: `levels.js` and `stress-recovery.js` ("Load, stress and spike tests on EKS", below).
- `base/`: the `TestRun` every test starts from, `k6-test`, with the scripts' ConfigMap.
- One folder per test, each renaming the `TestRun` and setting its environment:
    - `smoke/` (`k6-smoke`): staging, 1 virtual user for a minute, to find script errors before a larger test;
    - `load/` (`k6-load`): staging, the load profile for 15 minutes;
    - `baseline/` (`k6-baseline`): production (`russetleaf.dev`), the load profile for 15 minutes, in the maintenance window, as a change under [ADR 1063](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1063-change-management/);
    - `spike/` (`k6-spike`) and `spike-production/` (`k6-spike-production`), `soak/` (`k6-soak`) and `breakpoint/` (`k6-breakpoint`): the stress tests of step 7.12;
    - `aws-load/` (`k6-aws-load`), `aws-stress/` (`k6-aws-stress`), `aws-spike/` (`k6-aws-spike`) and `aws-edge/` (`k6-aws-edge`): the EKS tests of Phase 3 step 5.4, against aws.russetleaf.dev.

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

## Stress, spike and soak tests

The tests of [step 7.12](https://docs.russetleaf.dev/specs/phase-1/7.12-stress-spike-soak/) measure the breaking point, the behavior under a surge and over a long night. They run in the order Grafana's breakpoint page sets ("Run breakpoints only when the system is known to perform under all other test types"): the spike, then the soak, then the breakpoint. Each starts from the load profile's rate, the baseline's 5 page views a second, and keeps each journey's share of it.

| Test | Script | `TestRun` | Load | Stops |
|---|---|---|---|---|
| Spike, staging | `spike.js` | `k6-spike` | 2 minutes at the baseline rate, 10 times that rate within 10 seconds (`SPIKE_MULTIPLE`), held 2 minutes, back to the baseline rate within 10 seconds, 5 minutes there | At the end, about 9.5 minutes |
| Spike, production | `spike.js` | `k6-spike-production` | The same, against `russetleaf.dev`, at a quiet time, as a change under [ADR 1063](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1063-change-management/) | At the end |
| Soak | `soak.js` | `k6-soak` | The baseline rate for 6 hours (`DURATION`), overnight | At the end |
| Breakpoint | `breakpoint.js` | `k6-breakpoint` | From the baseline rate up to 100 times it (`BREAKPOINT_MULTIPLE`) over an hour (`RAMP`), with the ramping arrival rate | When the whole run's 95th-percentile latency passes 1 second or its errors pass 1% (`abortOnFail`, after 30 seconds' grace), or at the end |

- **Where they run:** the `TestRun`s target staging, except `k6-spike-production`. Step 7.12's decision 1, pending with the operator, places the soak and the breakpoint; the `TestRun`s are the same under every option, and only under its option B (both in production) does `SITE_HOST` become `russetleaf.dev`.
- **One runner:** every `TestRun` keeps `parallelism: 1`, so its thresholds see every request. k6 evaluates thresholds per instance, and the operator does not document whether `abortOnFail` stops every runner; a breakpoint with two or more runners waits for step 7.12's rehearsal with two runners. Until then, the operator watches the breakpoint and stops it by deleting its `TestRun`.
- **The generator of the breakpoint test** has a CPU limit of 2 cores and 1 GiB of memory (the others, 1 core and 512 MiB; [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/)); the `rl-k6` dashboard's panel for the generators' CPU shows whether it, rather than the site, saturated first.
- **Virtual users within the runner's memory:** k6 says "Simple tests use ~1-5MB per VU. (1000VUs = 1-5GB)" ([running large tests](https://grafana.com/docs/k6/latest/testing-guides/running-large-tests/)). At 5 MB a virtual user, the top of that range, the breakpoint and `stress-recovery.js` start at most 150 virtual users in all (about 750 MiB of their 1 GiB; the stress test takes its recovery scenarios' share out first) and the spike and `levels.js` at most 80 (about 400 MiB of 512 MiB), split evenly over the journeys (`vusPerScenario` in `lib-common.js`). Before the first breakpoint, measure this suite's real use per virtual user, by k6's method: a run with `MAX_VUS=100`, its runner pod's memory near the end read with `kubectl top pod`, divided by 100. Then set the totals from that figure in a pull request. Until then, a breakpoint that reports `dropped_iterations` ran out of virtual users: the generator, not the site, limited the rate.
- **Before each run,** besides the checks under "Running a test by hand": no node-failure drill (step 7.11) or Talos upgrade under way, and nothing else scheduled for the soak's night.
- **Running one:** as under "Running a test by hand", with the folder and the test ID in place of the smoke test's, for example `kubectl kustomize perf/spike | sed 's/value: spike-manual$/value: spike-6.9.1-1/' | kubectl apply -f -`. Each folder's default test ID is `<folder>-manual`.

## Load, stress and spike tests on EKS

Phase 3 [step 5.4](https://docs.russetleaf.dev/specs/phase-3/5.4-load-stress-and-spike-tests/) runs the same journeys on `rl-use1` during a demo. The results give the capacity and cost plan its figures: how the HPA and Karpenter respond, where latency and errors start to rise, the bottleneck, and the cost per hour and per 1,000 visitors. Each test starts from the load profile's rate (5 page views a second) and keeps each journey's share. Every `TestRun` sets `SITE_HOST` to `aws.russetleaf.dev` and turns off the admin sign-in, since `/wp-admin` is behind the ALB's Google sign-in.

The in-cluster targets in the table follow option B of spec 5.4's pending decision on where the runners send the load ("Targets", below).

| Test | Script | `TestRun` | Target | Load | Stops |
|---|---|---|---|---|---|
| Load | `levels.js` | `k6-aws-load` | WordPress's Service | 1, 2 and 4 times the rate (`LEVELS`), each reached over a minute and held 10 minutes (`LEVEL_DURATION`) | At the end, about 33 minutes |
| Stress with recovery | `stress-recovery.js` | `k6-aws-stress` | WordPress's Service | Up to 100 times the rate (`STRESS_MULTIPLE`) over an hour (`RAMP`), back to the rate within 30 seconds, then 10 minutes there (`RECOVERY`) | At the end; nothing stops it on a failed threshold, so the recovery is measured |
| Spike | `spike.js` | `k6-aws-spike` | WordPress's Service | 2 minutes at the rate, 10 times it within 10 seconds, held 10 minutes (`SPIKE_HOLD`, so Karpenter's nodes join within the surge), back within 10 seconds, 5 minutes there | At the end, about 17 minutes |
| Edge | `mix.js` | `k6-aws-edge` | `https://aws.russetleaf.dev`, through CloudFront and the ALB | The load profile's rate for 2 minutes (`DURATION`), about 600 requests | At the end |

- **Targets (pending the operator's decision):** where the load, stress and spike tests send their requests waits for spec 5.4's [pending decision on where the runners send the load](https://docs.russetleaf.dev/specs/phase-3/5.4-load-stress-and-spike-tests/#pending-decision-2026-12-29-where-the-runners-send-the-load). These folders follow its recommendation, option B, until it is answered, and change with it if another option is chosen. Under B, most of the load goes to WordPress's Service inside the cluster (`BASE_URL`, `http://wordpress.wordpress.svc.cluster.local`: the chart names its Service after its full name, `wordpress`, in the namespace `wordpress`; checked against step 3.1's overlay before the first run). It never reaches CloudFront, whose Free plan counts every request toward its 1 million a month ([ADR 3009](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3009-edge-waf-on-cloudfront-free-plan/)). The edge test is the only one that goes through the full path. It runs only while spec 5.4's temporary allow rule for the NAT gateways' addresses is on both web ACLs, and the second OpenTofu pull request removes the rule in the same session.
- **The levels** come from step 7.12's on-premises results (spec 5.4). They change per session without a script change, as the test ID does, for example `kubectl kustomize perf/aws-load | sed 's/value: aws-load-manual$/value: aws-load-1-1/; s/value: 1,2,4$/value: 1,3,6/' | kubectl apply -f -`.
- **Reading the stress test:** the ramp's thresholds fail by design. The breaking point is where the `rl-k6` dashboard shows the run's 95th-percentile latency passing 1 second or its errors passing 1%. The recovery is in the `RL_K6_SUMMARY` line's `<journey>_recovery` entries, each held to the design's limits. The operator watches the run and deletes its `TestRun` if the stack fails in a way it cannot recover from. The NodePool's limits cap the nodes the ramp can add.
- **Results:** the runners remote-write to Prometheus by the same Service name as on premises (`monitoring-kube-prometheus-prometheus.monitoring`), which step 2.4's monitoring overlay keeps.
- **Before the first run on EKS,** three things that these folders do not provide must be in place:
    - the k6 Operator on `rl-use1` (`platform/k6-operator/overlays/aws`, synced only for the test session);
    - its runners' egress in that overlay's network policies: WordPress's pods on port 80 for the in-cluster tests, and port 443 out through the NAT gateways for the edge test;
    - an ingress rule in WordPress's AWS network policy that admits the runners from `k6-operator`, beside the VPC range it admits for the ALB.

## Checks in CI

The `manifests` job runs `k6 inspect` on each script in the smoke and load profiles, which initializes it and prints its options without running an iteration, and renders each test folder beside the Applications, so `kubeconform` and Checkov check the `TestRun`s and the ConfigMap. The k6 version CI runs (`.mise.toml`) and the image the `TestRun`s run move together in Renovate's `k6` group.
