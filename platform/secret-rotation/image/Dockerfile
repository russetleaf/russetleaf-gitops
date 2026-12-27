# ghcr.io/russetleaf/rl-secret-rotation (step 4.5, decision 5): the rotation job's image,
# built from the repository's root by .github/workflows/secret-rotation-image.yml, and
# deployed by digest. It holds the script and the shared library at the same relative
# paths as in the repository, and the three clients the script calls:
#   - kubectl, from the Kubernetes project's own image, within one minor version of the
#     cluster;
#   - valkey-cli, from the Valkey image the cache runs (both on Debian trixie);
#   - the MariaDB client, from Debian trixie's packages.
# Every base image is pinned by digest; Renovate moves them.
FROM docker.io/valkey/valkey:9.2.2@sha256:4f4df4329a2987d49cc51196136f523cbba2f8bd331cca23a7d85ca058e2d28d AS valkey
FROM registry.k8s.io/kubectl:v1.36.8@sha256:77966e0fd3e051675279e947dd669df39ed9875f46ca4a0320a99e0d20c5f7e3 AS kubectl

FROM docker.io/library/debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979

# The packages follow the pinned base's release; a rebuild takes their security updates,
# so their versions are not pinned (Trivy scans what each build gets).
# hadolint ignore=DL3008
RUN apt-get update \
  && apt-get install -y --no-install-recommends ca-certificates mariadb-client \
  && rm -rf /var/lib/apt/lists/*

COPY --from=valkey /usr/local/bin/valkey-cli /usr/local/bin/valkey-cli
COPY --from=kubectl /bin/kubectl /usr/local/bin/kubectl
COPY scripts/lib/common.sh /opt/russetleaf/scripts/lib/common.sh
COPY --chmod=0755 scripts/secret-rotation/rotate-secrets.sh /opt/russetleaf/scripts/secret-rotation/rotate-secrets.sh

# Links the package to its repository on GHCR.
LABEL org.opencontainers.image.source=https://github.com/russetleaf/russetleaf-gitops
# The user has no home directory, and the root filesystem is read-only: tools that
# write to HOME use the pod's /tmp.
ENV HOME=/tmp
USER 65532:65532
ENTRYPOINT ["/opt/russetleaf/scripts/secret-rotation/rotate-secrets.sh"]
