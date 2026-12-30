# `platform/crowdsec`: intrusion prevention

CrowdSec on `rl-onprem` (Phase 1 [step 7.9](https://docs.russetleaf.dev/specs/phase-1/7.9-crowdsec/); [ADR 1017](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1017-intrusion-detection-and-prevention/)): the CrowdSec chart `crowdsec` 0.24.3 (CrowdSec v1.8.2, `https://crowdsecurity.github.io/helm-charts`). The Application `crowdsec` (wave 5) renders the chart with `overlays/onprem/values.yaml` and adds this folder's own objects, in the namespace `crowdsec`. It has no automated sync until step 7.9's pending decisions are answered and the staging test passes; until then it is synced by hand.

## What is here

- `overlays/onprem/values.yaml`: the chart's values:
    - the Local API as one Deployment, its database and its configuration on `local-path` volumes (1 GiB and 100 MiB);
    - the agent as one Deployment that reads the WordPress container's log from Loki's `apps` tenant (the LogQL query in the values, sent with the header `X-Scope-OrgID: apps`), parsed as `apache2` (step 7.9 decision 2, A), with no host path; PENDING step 7.9 decision 2, reopened on 2026-12-30 for the operator;
    - the collections `crowdsecurity/apache2` and `crowdsecurity/wordpress`;
    - CrowdSec's default profiles (a 4-hour ban for an address or a range), each decision posted to `#rl-security` by the Slack plugin, whose webhook comes from the Local API's environment;
    - the allowlist `russetleaf/allowlist`: Better Stack's uptime-check addresses, from its published list; the private and loopback ranges are already allowed by CrowdSec's own `crowdsecurity/whitelists`;
    - machine registration with the token only from the pod subnet `10.244.0.0/16`, a trust boundary, **pending the operator** (step 7.9 decision 7, [`russetleaf-docs` pull request #1021](https://github.com/russetleaf/russetleaf-docs/pull/1021));
    - the Central API off (`DISABLE_ONLINE_API: "true"`), which is step 7.9 decision 3's default, **pending the operator**;
    - the containerd runtime, restricted security contexts and images by digest.
- `base/namespace.yaml`: the namespace `crowdsec`, `restricted` at every Pod Security mode.
- `base/externalsecret.yaml`: the Local API's two values (`csLapiSecret`, `registrationToken`), generated in the cluster by External Secrets' Password generator into `crowdsec-lapi-credentials`, **pending the operator** (step 7.9 decision 8, [`russetleaf-docs` pull request #1021](https://github.com/russetleaf/russetleaf-docs/pull/1021); the generator makes 96 characters, since the chart requires a `csLapiSecret` longer than 64); and the Slack webhook, from the Secrets Manager entry `rl/onprem/crowdsec/slack-webhook`, into `crowdsec-slack-webhook`.
- `base/networkpolicy.yaml`: the Local API admits only the agent on 8080 and reaches DNS, CrowdSec's hub and Slack's webhook address; the agent reaches DNS, the Local API, Loki on 3100 and the hub. Both are at step 6.3's rollout stage (default deny off).

## Not yet built

What step 7.9 still needs, outside this folder's first version:

- **The bouncer** (step 7.9 decision 1, pending the operator): nothing carries a ban to Cloudflare's edge yet, so decisions are recorded and posted to Slack but block nothing. The bouncer, its token `rl-onprem-crowdsec` (Secrets Manager `rl/onprem/crowdsec/cloudflare-token`) and its ingress rule to the Local API come with that decision.
- **The Central API** (step 7.9 decision 3, pending the operator): built as option B, the recommendation; option A removes the `DISABLE_ONLINE_API` entry.
- **The Secrets Manager entry** `rl/onprem/crowdsec/slack-webhook` in `russetleaf-infra` (`envs/onprem/secrets.tf`) and the webhook value set by hand; until then `crowdsec-slack-webhook` is not synced and the Local API does not start.
- **Loki's ingress rule** for the agent, in `platform/logging/base/networkpolicy.yaml`, once step 4.6's logging is on `main`; PENDING step 7.9 decision 2, which decides whether the agent reads Loki at all.
- **Whether the image starts as a non-root user:** the image runs as root by default, and its start script copies `/staging/etc/crowdsec` into `/etc/crowdsec`; the agent's init container also writes under `/staging`. How the Local API and the agent run under the restricted level is step 7.9 decision 5, pending the operator ([`russetleaf-docs` #713](https://github.com/russetleaf/russetleaf-docs/pull/713)); the namespace is not changed here.
- **The Checkov baseline entries** this folder adds to `.checkov-manifests.baseline` (pending the operator): each finding's requirement (or "not found") and the controls that limit it are rows Z1 to Z6 of the statement of applicability ([`russetleaf-docs` #713](https://github.com/russetleaf/russetleaf-docs/pull/713)); none is accepted until the operator answers. Merging this folder does silence CI on those findings, since Checkov skips every finding in the baseline, so the merge waits for the operator's answer on rows Z1 to Z6. Option A of step 7.9 decision 5 (a read-only root file system) would remove the `CKV_K8S_22` entries.
- **The workstation's egress address in the allowlist** (pending the operator, [step 7.9 decision 6](https://github.com/russetleaf/russetleaf-docs/blob/main/docs/specs/phase-1/7.9-crowdsec.md#decisions), added in [russetleaf-docs pull request #736](https://github.com/russetleaf/russetleaf-docs/pull/736); recommendation B, a second parser file from a Secret synced from Secrets Manager): the step 7.9 spec's approach lists it beside the monitors, but it is left out of `russetleaf/allowlist`. The address is the main network's public IPv4 address, which the project keeps out of Git (as `envs/aws` keeps it in its ignored `aws.auto.tfvars`), and this repository is public, so writing it in `overlays/onprem/values.yaml` would publish it. Adding it without Git (a parser file from a Secret, or CrowdSec's `cscli allowlists` in the Local API's database) changes what the build does from the spec, so it goes to the operator; until then, a ban on the workstation's address is removed with `cscli decisions delete`, and blocks nothing before the bouncer exists (decision 1).
- **The CPU limits** of the Local API and the agent (500m each, pending the operator, marked `PENDING` in `overlays/onprem/values.yaml`): [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/) sets no CPU limit by default and names no neighbor that either protects, so both depart from it. They are improvement I1-211, settled with decision 3 of the Phase 3 step 2.2 spec ([`russetleaf-docs` #636](https://github.com/russetleaf/russetleaf-docs/pull/636)): removed, with Checkov's `CKV_K8S_11` recorded in the baseline, or kept under an update to the ADR.
- **The hub's addresses:** the network policies allow `cdn-hub.crowdsec.net` (the hub index in CrowdSec v1.8.2's `pkg/cwhub/cwhub.go`) and `hub-data.crowdsec.net` (items' data files); the first start's Hubble flows confirm no other address is needed.
- **The address WordPress logs:** CrowdSec sees what Apache logs, the visitor's address from `CF-Connecting-IP` only once step 5.1's image trusts the gateway's range (step 7.9 decision 4, pending); until then the agent may see the gateway's address, which `crowdsecurity/whitelists` allows, so nothing is banned.
- The Kyverno exceptions, if any, once step 6.1's Kyverno is on `main`; the requests, sized from a first week's use and recorded in the design's capacity table; the staging test; and the `CrowdSec` section of the runbook.

## Checking the allowlist

Better Stack publishes its uptime checks' addresses at `https://uptime.betterstack.com/ips.txt`. At the quarterly review, compare the list in `overlays/onprem/values.yaml` with that page (read on 2026-12-29: 46 IPv4 addresses) and update it in a pull request.

## References

- The CrowdSec chart `crowdsec` 0.24.3: its `values.yaml`, `templates/agent-deployment.yaml` (the host paths for `docker`, the init container), `templates/lapi-deployment.yaml`, `templates/acquis-configmap.yaml` and `templates/_helpers.tpl` (the generated secrets, `IsOnlineAPIDisabled`), checked 2026-12-29
- CrowdSec v1.8.2: `build/docker/Dockerfile` (the image's user and staging folder), `config/profiles.yaml` (the default bans), `cmd/notification-slack/slack.yaml` (the plugin's settings), `pkg/csplugin/broker.go` (environment variables expanded in a plugin's configuration) and `pkg/cwhub/cwhub.go` (the hub's address), checked 2026-12-29
- CrowdSec: ["Loki" data source](https://docs.crowdsec.net/docs/next/log_processor/data_sources/loki/), checked 2026-12-28 (step 7.9 spec)
- The CrowdSec hub: the collections `crowdsecurity/apache2` and `crowdsecurity/wordpress`, and the parser `crowdsecurity/whitelists`, checked 2026-12-29
