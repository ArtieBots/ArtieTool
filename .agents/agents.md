# ArtieTool - Agent Guidelines

## Overview

`ArtieTool` is the build, test, flash and deployment engine for the Artie ecosystem. It orchestrates workspace resolution, Docker image builds, Yocto image creation and Helm chart deployment.

## Core Packages

- `artietool/workspace.py` - resolves component repositories.
- `artietool/build/` - build jobs for Docker images, Yocto images, etc.
- `artietool/deploy/` - deployment logic using Helm.
- `artietool/TASKS.md` - declarative task definitions used by the CLI.

## Releasing

- Releases reach PyPI only through CI: push a tag `v<version>` matching `VERSION`. See
  https://github.com/ArtieBots/ArDK/blob/main/docs/contributing/publishing-to-pypi.md. Never upload by hand.

## Typical CLI Commands

```bash
artie-tool workspace status     # show where each component is checked out
artie-tool workspace sync       # clone or update component repos
artie-tool build all            # build every component
artie-tool deploy artie         # deploy the full stack to a cluster
artie-tool test all             # run unit/integration tests
```

## Development & Testing

- Jobs are defined in `artietool/infrastructure/` and can be run individually.
- New tasks should be added to `TASKS.md` and implemented as a subclass of `artietool/infrastructure/task.py`.

## Contribution Guidelines

- Follow the style guide in `docs/contributing/artie-tool-contributions.md`.
- Keep the workspace configuration reproducible; avoid hard‑coded paths.
- Update documentation in `README.md` and `docs/` when adding new commands or task types.
