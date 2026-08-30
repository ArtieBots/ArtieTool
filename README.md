# ArtieTool

Build system, test harness and deployment tool for Artie.

Artie Tool builds, tests, flashes and deploys every Artie component. It locates each
component through a workspace configuration rather than assuming they share a
directory, so the components can live in separate repositories.

```bash
pip install artietool
artie-tool workspace status   # where each component resolves to
artie-tool workspace sync     # clone or fetch them
artie-tool build all
```

See [TASKS.md](./artietool/TASKS.md) for the task definition format.

## About Artie

Artie is an open source developmental robotics platform. The documentation,
the getting started guide and the architecture overview live in the main
repository: https://github.com/ArtieBots/Artie

This repository was split out of that one; its history is preserved.
