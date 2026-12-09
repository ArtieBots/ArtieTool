# ArtieTool

Build system, test harness and deployment tool for Artie.

Artie Tool builds, tests, flashes and deploys every Artie component. It locates each
component through a workspace configuration rather than assuming they share a
directory, so the components can live in separate repositories.

Artie Tool isn't on PyPI yet, so install it from source, and keep the clone (it is installed
from it in editable mode):

```bash
git clone https://github.com/ArtieBots/ArtieTool.git
cd ArtieTool
pip install -r requirements.txt     # Artie Tool, plus the ArDK libraries it needs
artie-tool workspace status   # where each component resolves to
artie-tool workspace sync     # clone or fetch them
artie-tool build all
```

See [TASKS.md](https://github.com/ArtieBots/ArtieTool/blob/main/artietool/TASKS.md) for the task definition format, and the
[docs](https://github.com/ArtieBots/ArtieTool/tree/main/docs) for contributing to Artie Tool itself.

## About Artie

The Artie Project is an open source developmental robotics platform, research effort, and reference robot.
The documentation, the getting started guide, and the architecture overview live in the main
repository: https://github.com/ArtieBots/Artie
