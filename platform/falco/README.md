# `platform/falco`: runtime detection

Falco on every node of `rl-onprem` (Phase 1 [step 7.1](https://docs.russetleaf.dev/specs/phase-1/7.1-falco/); [ADR 1015](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1015-process-allow-listing/)): the Falco project's chart `falco` 9.2.2 (Falco 0.45.2, `https://falcosecurity.github.io/charts`) as a DaemonSet with the modern eBPF probe, and Falcosidekick as the chart's dependency (its bundled chart `falcosidekick` 0.14.1, running Falcosidekick 2.35.1). The Application `falco` (wave 0) renders the chart with `overlays/onprem/values.yaml` and adds this folder's own objects, in the namespace `falco`.

## What is here

- `overlays/onprem/values.yaml`: the chart's values:
    - the modern eBPF probe, embedded in Falco, so nothing is built against Talos's signed kernel, in least-privileged mode: the capabilities `BPF`, `SYS_RESOURCE`, `PERFMON` and `SYS_PTRACE` instead of a privileged container (**PENDING the operator:** the four capabilities are row J1 of the statement of applicability, step 7.1's decision 7, recommended B: accepted, with Falco synced only once step 6.1's Kyverno exception `falco-host-access` is enforcing);
    - the container plugin reading Talos's CRI socket only, so `/run/containerd` is the only runtime folder mounted from the host (**PENDING the operator:** the narrowing is step 7.1's decision 5, and the writable `/run/containerd` mount and the AppArmor profile `unconfined` the chart sets are row J9 of the statement of applicability, decision 6 of the chart baseline deviations spec, both in [russetleaf-docs pull request #750](https://github.com/russetleaf/russetleaf-docs/pull/750), which replaces #586);
    - `rule_matching: all`, so every matching rule fires (**PENDING the operator:** step 7.1's decision 4, in [russetleaf-docs pull request #750](https://github.com/russetleaf/russetleaf-docs/pull/750), built as its option A, recommended);
    - Falco's metrics and its ServiceMonitor;
    - Falcosidekick sending events at `warning` and above to Alertmanager, labeled `team=security`, and every event to Loki's `security` tenant, its configuration passed by the chart as environment variables from the Secret `falco-falcosidekick` (**PENDING the operator:** row J5 of the statement of applicability, step 7.1's decision 8, recommended C: accepted while the Secret holds no credential, moved to a file before the first one);
    - images by digest;
    - for the two points still pending (step 7.1 decisions 2 and 3): `falcoctl` off (`falcoctl.artifact.install.enabled` and `falcoctl.artifact.follow.enabled` both `false`), so Falco loads the rules embedded in its image, which is decision 2's recommended option B, **PENDING the operator** (the chart's default, option A, follows `falco-rules:5` from `ghcr.io` and departs from [ADR 1011](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1011-update-strategy/)); and the chart's default for Kubernetes metadata, from the container runtime's annotations.
- `base/namespace.yaml`: the namespace `falco`, `privileged` at every Pod Security mode, since the probe's capabilities and host paths are beyond the baseline level.
- `base/falco-rules/`: the custom rules, one file per concern, loaded after Falco's own rules in name order, made into the ConfigMap `falco-custom-rules` and mounted at `/etc/falco/rules.d`:
    - `00-workloads.yaml`: the macros and lists naming the WordPress Deployment's pods (`app.kubernetes.io/name=wordpress`, `app.kubernetes.io/component=web`), its containers and its start;
    - `allow-lists.yaml`: the process allow-lists of the WordPress container (`apache2`, `php`, and the entrypoint scripts with the programs they run at start) and of the `apache-exporter` sidecar (`apache_exporter`);
    - `wordpress-code-writes.yaml`: an open for writing, a rename, a link or a removal under `/usr/src/wordpress`, refused or not;
    - `wordpress-shell.yaml`: a shell in a WordPress pod.
- `base/servicemonitor.yaml`: Falcosidekick's ServiceMonitor.
- `base/rules/falco.yaml`: the alerts `FalcoNotRunning`, `FalcosidekickOutputErrors` and `FalcoEventsDropped`, with runbooks in [`docs/runbooks/`](../../docs/runbooks/README.md) and `promtool` tests in `base/rules/tests/`.

Each custom rule is tagged with its MITRE ATT&CK technique (`T1059`, `T1059.004`, `T1505.003`) and `russetleaf`, so step 7.15 can generate the coverage map from the tags. The Jobs of the WordPress chart (`wordpress-cron`, `wordpress-install`) are not watched by these rules: they run wp-cli, and the install Job runs a bash script.

## The rules in CI

CI's manifests job runs `tools/validate_falco_rules.py`, which validates Falco's own rules file and then each file in `base/falco-rules/` with `falco -V`, in the Falco image `overlays/onprem/values.yaml` pins, with no network. A rule that Falco would refuse to load fails the build. To run it locally (Docker and `uv` installed):

```bash
uv run --no-project --with 'pyyaml==6.0.5' python3 tools/validate_falco_rules.py
```

Expected: each file followed by `Ok` (`00-workloads.yaml` with `Ok, with warnings`, since its macros are used only by the later files), and exit status 0.

Falco reloads when a rules file changes (`watch_config_files`, on by default), so a merged rules change takes effect once the ConfigMap reaches the pods, within about a minute of the sync.

## Where events go

| Event | Alertmanager (Slack) | Loki `security` tenant |
|---|---|---|
| A custom rule (priority `WARNING` or `ERROR`) | `#rl-security`, through the route `team = "security"` | Yes, kept 90 days |
| An upstream rule at `WARNING` or above | `#rl-security` | Yes |
| Any rule at `CRITICAL` or above (Alertmanager severity `critical`) | `#rl-security`, `#rl-critical` and `#rl-onprem-alerts`, through the security route's two child routes (`platform/monitoring/overlays/onprem/values.yaml`; **PENDING the operator** in place of the spec's `continue: true`, step 7.1's decision 6, [russetleaf-docs pull request #782](https://github.com/russetleaf/russetleaf-docs/pull/782), into #750) | Yes |
| An event below `WARNING` | No | Yes |

Falcosidekick names each alert after its rule (`alertname`), with the labels `rule`, `priority`, `source`, `tags` and the event's Kubernetes fields.

## Not yet built

What step 7.1 still needs, outside this folder's first version:

- step 7.1 decisions 2 (`falcoctl`) and 3 (Kubernetes metadata), and decision 1 (the gVisor runner pods), all pending the operator;
- the Kyverno `PolicyException` `falco-host-access`, once step 6.1's Kyverno is on `main`;
- Falco's egress in step 6.3's network policies (to Alertmanager, to Loki, and to `ghcr.io` only if the operator's answer to decision 2 turns `falcoctl` on);
- the `security` tenant's 90-day retention in step 4.6's Loki values, once Loki is on `main`; until then Falcosidekick's Loki output fails, which `FalcosidekickOutputErrors` reports;
- the first restart's events, read before the allow-lists are trusted, and the test of the write rule on a refused open (step 7.1 spec, "For the verifier");
- the requests, sized from a first week's use;
- the acceptance tests.

## References

- The Falco project's chart `falco` 9.2.2: its `values.yaml`, `templates/pod-template.tpl` (the capabilities, host paths and AppArmor annotation) and `templates/_helpers.tpl` (the container plugin's volumes), checked 2026-12-29
- Falcosidekick 2.35.1: `outputs/alertmanager.go` (the labels and the severity map), `outputs/constants.go` (the statuses `ok` and `error`) and `stats_prometheus.go` (the outputs counter), checked 2026-12-29
- Falco 0.45.2: its image's `/etc/falco/falco.yaml` (`buf_size_preset`, `rule_matching`) and `/etc/falco/falco_rules.yaml` (the macros `spawned_process`, `container`, `shell_procs`, `open_write`), and `falco --list` (the fields), checked 2026-12-29
- Falco: ["Metrics"](https://falco.org/docs/concepts/metrics/) (`falcosecurity_scap_n_drops_total`), checked 2026-12-29
