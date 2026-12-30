# Instructions for working in `russetleaf-gitops`

This repo holds the Argo CD applications and Kubernetes manifests of the RussetLeaf project, and the operational documents in `docs/`. These instructions apply to anyone working here, people and coding agents alike; `CLAUDE.md` imports this file so Claude Code reads it at the start of every session.

The rules shared by every RussetLeaf repo are in [russetleaf-docs' AGENTS.md](https://github.com/russetleaf/russetleaf-docs/blob/main/AGENTS.md); read them before working here.

## Working in the repo

- **Where documents go:** this repo's `docs/` holds what belongs with this repo's code, and `russetleaf-docs` the plans, ADRs and setup guides.

## Argo CD and the manifests

- **Merging is the apply:** the root Application syncs `bootstrap/onprem/` from `main`, and everything in it except Cilium syncs automatically ([`bootstrap/onprem/README.md`](bootstrap/onprem/README.md)), so merging a pull request that changes what an Application syncs changes the cluster. Such a merge is a production change under [ADR 1063](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1063-change-management/), and its pull request fills in the template's Change section.
- **Cilium syncs only by hand,** since a broken networking change would stop Argo CD from syncing its revert. The Cilium and Argo CD values files are also what `russetleaf-infra/envs/onprem` renders for a fresh bootstrap, so the two never differ ([`bootstrap/onprem/README.md`](bootstrap/onprem/README.md)).
- **Sync waves:** an Application whose `ExternalSecret`s use the `external-secrets-aws` store goes in wave 2 or later; a CRD Application whose deletion would delete data (`mariadb-operator-crds`) is never pruned and has no resources finalizer ([`bootstrap/onprem/README.md`](bootstrap/onprem/README.md)).
- **Pins:** images in plain manifests are pinned by tag and digest in the `images:` list of their `kustomization.yaml`; a chart's version is its Application's `targetRevision`; Renovate updates both. A chart source left at the placeholder digest (`sha256:` and 64 zeros) fails `tools/render_manifests.py --forbid-placeholders`, which CI runs on every pull request that is not a draft.
- **Alert rules** are `PrometheusRule` objects in `platform/<component>/base/rules/`, each alert with `severity`, `summary`, `description` and a `runbook_url` to `docs/runbooks/<alert>.md`, and unit tests in `rules/tests/`.
- **References:** an ADR or another page of the docs site is linked by its address on `docs.russetleaf.dev`; this repo's own documents by relative links.

## Copies of the shared tooling

`scripts/lib/common.sh`, `scripts/lib/bats-helpers.bash`, `tools/check_bash_style.py`, `tools/claude_bash_hook.py`, the guard hook `tools/claude_guard_hook.py` (wired as a `PreToolUse` hook on Bash in `.claude/settings.json`), the doc tools, `.vale.ini`, `.markdownlint-cli2.yaml` and the Vale vocabulary are identical copies of the ones in `russetleaf-docs`: change them only there, then copy them here. CI fails when a copy differs, or when the guard hook is missing or not wired ([risk register](https://docs.russetleaf.dev/security/risk-register/), R18).

The merge gate, `tools/check_merge_gate.py` and its test `tools/tests/test_check_merge_gate.py`, are identical copies of the ones on `russetleaf-docs`' `main` too ([russetleaf-docs pull request #924](https://github.com/russetleaf/russetleaf-docs/pull/924)). The tool imports `change_section_filled()` from the guard hook; the guard hook stays at the copy CI pins (`russetleaf-docs` commit `ec40165`) until the operator moves the pin in `.github/workflows/ci.yml`. Once the merge-gate workflow and rulesets are built and in force ([agent merge gate spec](https://docs.russetleaf.dev/specs/phase-1/agent-merge-gate/)), the workflow `.github/workflows/merge-gate.yml` runs it as the required check `merge-gate` (decision brief 259, option D), and a production change then cannot merge without the operator's approving review of its head commit. CI does not yet compare the merge gate's copies with `russetleaf-docs`. This repo's production paths are in `.github/merge-gate-paths.txt` (merge-gate decision 6, option A: every path except `docs/` and Markdown files), which the gate reads from the base branch and which is on its own list; `tools/tests/test_merge_gate_paths_list.py` checks it through the gate's own matcher.

## Third-party files

The files under `platform/kyverno-policies/library/` (copied unchanged from Kyverno's policy library) and the four policies adapted from it in `platform/kyverno-policies/base/project/` (`require-labels`, `require-probes`, `restrict-image-registries`, `unique-ingress-paths`) are under the Apache License 2.0 ([ADR 1049](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1049-licensing/)): the library's `LICENSE` file stays with them, and each adapted file keeps its notice of origin and of what was changed, as the license's section 4 asks. A new file adapted from the library is added to this list.

## Checks before finishing

Run these, and fix anything they report:

```bash
pre-commit run --all-files
python3 tools/render_manifests.py --out rendered
kubeconform -strict -summary -skip CustomResourceDefinition -kubernetes-version 1.36.8 -schema-location default -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/c8d113b36f975e6aa942b34a80a2074d242dea08/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' rendered
checkov -d rendered --framework kubernetes --compact --baseline .checkov-manifests.baseline
mise exec aqua:prometheus/prometheus@3.17.0 -- python3 tools/test_alert_rules.py
```

CI also runs markdownlint. Install the hooks once per clone with `pre-commit install`, and Vale's style package with `vale sync`.
