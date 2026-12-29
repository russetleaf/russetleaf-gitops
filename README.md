# `russetleaf-gitops`

The GitOps repo of the RussetLeaf project: the Argo CD applications and Kubernetes manifests for both sites, and the operational documents in `docs/` (runbooks, SLO definitions, performance and security reports, the Talos hardening notes).

The project's documentation, plans and architecture decisions are published at [docs.russetleaf.dev](https://docs.russetleaf.dev/) from the [russetleaf-docs](https://github.com/russetleaf/russetleaf-docs) repo, which also lists every RussetLeaf repo.

## Layout

- `bootstrap/onprem/`: the root Application, the AppProjects and one Application per component ([its README](bootstrap/onprem/README.md)).
- `platform/<component>/`: cluster services (Cilium, Argo CD, storage, cert-manager, trust-manager, the internal CA, External Secrets and its AWS store, the Gateway API CRDs, the gateway `ingress`, cloudflared, the `prometheus-operator` CRDs, monitoring, MariaDB Operator, the database `mariadb`, the cache `valkey` and the password rotation `secret-rotation`, and later logging and the rest), with `base/` for what both sites share and `overlays/onprem/` for `rl-onprem`; a chart's values are in `overlays/onprem/values.yaml`.
- `apps/<component>/`: the applications, laid out the same way.
- `scripts/<area>/`: bash scripts under the bash script standard, with their tests in `tests/` (`scripts/secret-rotation/`, the rotation job's script, built into its image from `platform/secret-rotation/image/`).
- `tools/render_manifests.py`: renders what Argo CD would apply, for CI's `kubeconform` and Checkov checks (`.checkov-manifests.baseline` holds the charts' accepted findings). A source pinned at the placeholder digest (`sha256:` and 64 zeros, until the chart's first release) is skipped, and `--forbid-placeholders` fails while any remains; CI runs that check on every pull request that is not a draft and on every push to `main`.
- `tools/kind_platform.py` and `ci/kind/`: CI's `kind-platform` job, which checks that changed platform components start in a kind cluster.

To check a change locally, render it and run the same checks as CI:

```bash
python3 tools/render_manifests.py --out rendered
kubeconform -strict -summary -skip CustomResourceDefinition -kubernetes-version 1.36.8 -schema-location default -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/c8d113b36f975e6aa942b34a80a2074d242dea08/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' rendered
checkov -d rendered --framework kubernetes --compact --baseline .checkov-manifests.baseline
```

CI's `kind-platform` job (step 5.4) also installs changed platform components into a throwaway kind cluster, `rl-ci`, to check they start: `tools/kind_platform.py` installs a base layer (the Prometheus Operator's CRDs, cert-manager, External Secrets without an AWS store, and the self-signed ClusterIssuer `internal-ca` in `ci/kind/`), then trust-manager, Valkey or MariaDB Operator when a change touches them, each with its Application's chart, version and values; its plan names the components left out and why. To run it locally, from a branch:

```bash
python3 tools/kind_platform.py plan --base origin/main
kind create cluster --config ci/kind/kind.yaml
python3 tools/kind_platform.py install --base origin/main
kind delete cluster --name rl-ci
```

On a machine where Docker needs `sudo` (the operator's workstation, where the operator is not in the `docker` group), `kind` needs it too, since it drives Docker. `sudo kind` would write the cluster's kubeconfig into root's home, where `kubectl`, `helm` and `tools/kind_platform.py` cannot find the context `kind-rl-ci`, so kind is given a file in the user's own home, and the run uses it. Each `sudo` asks for a YubiKey touch, then the workstation login password from the Bitwarden item `rl-onprem-ws01 - login`:

```bash
python3 tools/kind_platform.py plan --base origin/main
export KUBECONFIG="${HOME}/.kube/kind-rl-ci"
sudo kind create cluster --config ci/kind/kind.yaml --kubeconfig "${KUBECONFIG}"
sudo chown "$(id -u):$(id -g)" "${KUBECONFIG}"
python3 tools/kind_platform.py install --base origin/main
sudo kind delete cluster --name rl-ci --kubeconfig "${KUBECONFIG}"
```

`tools/kind_platform.py`, like `kubectl` and `helm`, reads the context from `KUBECONFIG`, and takes only its API server address (`https://127.0.0.1:<port>`) from it; `kubectl` and `helm` run as the user, not as root.

## Working in this repo

The conventions and checks are in [`AGENTS.md`](AGENTS.md). Install the hooks once per clone:

```bash
pre-commit install
vale sync
```

## License

Licensed under the GNU General Public License v3.0: see [`LICENSE`](LICENSE). The one exception is the RussetLeaf **name and logo**, which are reserved and kept only in `brand/` folders ([ADR 1049](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1049-licensing/)).

## Alert rules

Alert rules are `PrometheusRule` objects in `platform/<component>/base/rules/`, each alert with `severity`, `summary`, `description` and a `runbook_url` to `docs/runbooks/<alert>.md`. Their unit tests are in `rules/tests/`; `tools/test_alert_rules.py` runs `promtool check rules` and `promtool test rules` on them, locally (`mise exec aqua:prometheus/prometheus@3.17.0 -- python3 tools/test_alert_rules.py`, since the tool runs `promtool` from a temporary folder, outside this repository's `.mise.toml`) and in CI, where a broken rule or a failed test fails the build (step 4.4).
