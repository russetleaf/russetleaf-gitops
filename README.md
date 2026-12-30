# `russetleaf-gitops`

The GitOps repo of the RussetLeaf project: the Argo CD applications and Kubernetes manifests for both sites, and the operational documents in `docs/` (runbooks, SLO definitions, performance and security reports, the Talos hardening notes).

The project's documentation, plans and architecture decisions are published at [docs.russetleaf.dev](https://docs.russetleaf.dev/) from the [russetleaf-docs](https://github.com/russetleaf/russetleaf-docs) repo, which also lists every RussetLeaf repo.

## Layout

- `bootstrap/onprem/`: the root Application, the AppProjects and one Application per component ([its README](bootstrap/onprem/README.md)).
- `platform/<component>/`: cluster services (Cilium, Argo CD, storage, cert-manager, trust-manager, the internal CA, External Secrets and its AWS store, the Gateway API CRDs, the gateway `ingress`, cloudflared, the `prometheus-operator` CRDs, monitoring, MariaDB Operator, the database `mariadb`, the cache `valkey`, the password rotation `secret-rotation`, Kyverno with its policies `kyverno-policies` and Policy Reporter, and later logging and the rest), with `base/` for what both sites share and `overlays/onprem/` for `rl-onprem`; a chart's values are in `overlays/onprem/values.yaml`.
- `apps/<component>/`: the applications, laid out the same way.
- `scripts/<area>/`: bash scripts under the bash script standard, with their tests in `tests/` (`scripts/secret-rotation/`, the rotation job's script, built into its image from `platform/secret-rotation/image/`).
- `tools/render_manifests.py`: renders what Argo CD would apply, for CI's `kubeconform` and Checkov checks (`.checkov-manifests.baseline` holds the charts' accepted findings). A source pinned at the placeholder digest (`sha256:` and 64 zeros, until the chart's first release) is skipped, and `--forbid-placeholders` fails while any remains; CI runs that check on every pull request that is not a draft and on every push to `main`. `tools/crd_schemas.py` gives kubeconform Kyverno's schemas from its chart.
- `tools/verify_upstream_images.py` and `tools/rbac_check.py`: CI's checks of the images Kyverno never sees at admission, and of Kubescape's RBAC findings against `docs/security/rbac-accepted.yaml` (step 6.1); `platform/kyverno-policies/README.md` describes the policies' own tests.
- `.github/mirror-images.txt`: the upstream images whose publishers do not sign them, which `.github/workflows/mirror-images.yml` copies by digest into `ghcr.io/russetleaf`, signs and attests from `main`, for the image policy `images-mirrored` to admit (step 6.1, decision 2A). Every entry is paused (commented out) until the operator answers the licence question for redistributing the images, so nothing is published yet.

To check a change locally, render it and run the same checks as CI:

```bash
python3 tools/render_manifests.py --out rendered
python3 tools/crd_schemas.py --rendered rendered --out crd-schemas --group policies.kyverno.io
kubeconform -strict -summary -skip CustomResourceDefinition -kubernetes-version 1.36.8 -schema-location default -schema-location 'crd-schemas/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/c8d113b36f975e6aa942b34a80a2074d242dea08/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' rendered
checkov -d rendered --framework kubernetes --compact --baseline .checkov-manifests.baseline
```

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
