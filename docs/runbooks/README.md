# Runbooks

The runbooks for the platform this repository deploys: one per alert, named after the alert (`<AlertName>.md`), each alert's `runbook_url` pointing to it, and the runbooks for situations no alert names, starting with [`incident-response.md`](incident-response.md). Every runbook follows [`TEMPLATE.md`](TEMPLATE.md).

The only list of runbooks, in every repository, with the step that writes each and how it is rehearsed, is the [runbook index](https://docs.russetleaf.dev/runbooks/) on the docs site ([ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/)). A new runbook gets its entry there in the same change.

The alerts that come with `kube-prometheus-stack`'s default rules (etcd, the kubelets, the API server, nodes, workloads) link to the upstream runbooks at `runbooks.prometheus-operator.dev`.
