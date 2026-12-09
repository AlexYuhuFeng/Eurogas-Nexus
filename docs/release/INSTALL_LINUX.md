# Linux Installation

> **Retired**: Native desktop installers (`.deb` / `.exe`) have been retired. EurogasNexus Core is delivered exclusively as a **Web client + API server + Python SDK** (see [DEPLOYMENT_ROLES-EN.md](../deployment/DEPLOYMENT_ROLES-EN.md)).

## Container & Web Deployment

Deploy the backend API + Web client on Linux (`linux/amd64` or `linux/arm64`) using the official Docker Compose server bundle (`deploy/runtime/`).

## Signing baseline

This repository does not publish an APT repository, so APT metadata signing is
not claimed. DEB integrity baseline is SHA-256 plus GitHub OIDC attestation.
When an operator enables GPG signing (`EUROGAS_NEXUS_GPG_SIGNING_ENABLED=true`),
a detached `.asc` signature is produced and verified; that still does not
create an APT repository.

## Validation matrix

- x64 and ARM64 builds are configured in release CI on `ubuntu-24.04` and
  `ubuntu-24.04-arm`, respectively. A workflow declaration is not evidence that
  the current checkout produced or installed either package.
- Install, upgrade, remove, package metadata/architecture checks and graphical
  launch require recorded acceptance against the actual generated DEB on each
  supported architecture. The packaging job alone does not exercise these flows.
