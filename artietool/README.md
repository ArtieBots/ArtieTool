# Artie Tool Design Document

This file is largely written by a Claude Sonnet model because there are
a ton of technical details to get right. It has been human-checked for accuracy.

Artie Tool is the build system, test harness, and release pipeline for every software
component of the Artie platform. It builds Docker images, Yocto images and
firmware; runs sanity, unit, integration, and on-hardware tests; flashes SD cards; deploys
Helm charts to an Artie Kubernetes cluster; and records reproducible release manifests.

This document describes how it is put together. For the format of the task
definition files that drive it, see [TASKS.md](./TASKS.md).

## 1. Context and requirements

### 1.1 Where Artie Tool sits

Artie is an open-source developmental-robotics platform. Its software is spread across
several components, each in its own Git repository:

| Component        | Repository                        | What it holds                                        |
| ---------------- | --------------------------------- | --------------------------------------------------- |
| `ardk`           | `ArtieBots/ArDK`                  | Base images, shared libraries, on-robot services, firmware libraries |
| `artiecli`       | `ArtieBots/ArtieCLI`             | The `artie-cli` operator/diagnostic tool            |
| `artieworkbench` | `ArtieBots/ArtieWorkbench`       | The Workbench UI                                     |
| `artiedaemons`   | `ArtieBots/ArtieDaemons`         | Host-side daemons                                    |
| `artie00`        | `ArtieBots/Artie00`             | The `artie00` reference robot (drivers, HW config)  |
| `artietool`      | `ArtieBots/ArtieTool`           | This tool                                            |

### 1.2 Functional requirements

Derived from the commands the tool exposes and the workflows it supports:

- **R1 - Build.** Produce Docker images (single-arch and multi-arch manifest lists),
  Yocto images, and firmware `.elf`/binary files from any component's source.
- **R2 - Test.** Run sanity checks, containerised unit and integration tests, and tests
  that execute against real Artie hardware, and emit both human-readable and
  CI-ingestible (JUnit XML) reports.
- **R3 - Flash.** Write a built Yocto image to a block device.
- **R4 - Deploy.** Install/upgrade/uninstall the Artie software stack (a hierarchy of
  Helm charts) on an Artie's K3s cluster.
- **R5 - Provision.** Join a physical Artie's single-board computers to the cluster
  (`install`) and cleanly remove them (`uninstall`), including certificate/CA setup.
- **R6 - Inspect.** Report the status of cluster nodes, pods, MCUs, sensors and
  actuators, and dump an Artie's hardware configuration (`status`, `get`).
- **R7 - Release.** Capture the exact combination of component versions and commits that
  were built and tested together, in a form that can be cited and later reproduced.

### 1.3 Non-functional requirements and constraints

- **R8 - No shared checkout.** Components live in separate repositories that a developer
  may clone anywhere. Artie Tool must locate them through configuration.
- **R9 - Components are self-describing.** Artie Tool must not hard-code what any
  component contains. A component declares its own build/test/flash/deploy tasks and
  ships its own Helm chart. TODO: Right now, this requirement is a bit broken by the
  integration test Docker compose files. Need to think about what to do with those,
  since they span more than one repo.
- **R10 - Independent versioning.** Each component versions on its own cadence. No single
  version number describes "an Artie"; that is what a release manifest is for.
- **R11 - Installable.** `pip install artietool` must work with no checkout of anything
  present. Bundled data (task schema, compose files) ships in the wheel.
- **R12 - Per-repository CI.** Each component's pipeline must be able to build and test
  *only that component*, pulling everything else from a registry, without rebuilding the
  world.
- **R13 - Parallel and interruptible.** Independent work runs concurrently; Ctrl-C leaves
  no stray containers or scratch directories behind. TODO: Definitely need to check on this one.
- **R14 - Degrade gracefully.** Missing `git`, a component with no checkout, an
  unwritten task file, a foreign-architecture image: warn and carry on where at all
  possible rather than aborting the run. And if it does have to abort, it must do
  so in a way that leaves things in a clean state.

## 2. Design principles

1. **Declarative tasks, imperative jobs.** *What* to build is data (YAML task files that
   a component author writes). *How* to build it is code (Python `Job` subclasses that
   Artie Tool ships). Adding a new driver image is a task file; adding a new *kind* of
   build step is a code change.
2. **Locate, don't assume.** Every path to component source flows through one module
   ([`workspace.py`](./workspace.py)). Nothing else computes "where is ArDK".
3. **Ownership follows the component.** A component's task files live in *its* repo
   (`.artie/tasks/`), its chart lives in *its* repo (`deploy/`). Crossing a component
   boundary in a task must be spelled out explicitly (`${REPO:ardk}`), never implied by
   directory layout.
4. **Task names are the UI.** The task name is the subcommand the user types
   (`artie-tool build driver-eyebrows`), so names are unique across the whole workspace.
5. **Do the least work.** An artifact that already exists (on disk, in a registry, on the
   cluster) should not be rebuilt by default. `--force-build` overrides this for explicitly-requested
   tasks only, never their dependencies. A corrallary of this is that we should cache aggressively.
6. **Processes, not threads, for tasks.** Task execution is parallelised with
   `multiprocessing`. Tasks shell out to Docker, mutate the filesystem, and must be
   isolated from each other's failures; the GIL makes threads a poor fit anyway.
7. **The manifest is the source of truth for "a release".** Builds and deployments can be
   pinned to a manifest so that a combination of component versions reproduces exactly.

## 3. Architecture overview

```
                         artie-tool  (console script → artietool.cli:main)
                                        │
                     ┌──────────────────┼───────────────────────────────┐
                     │  argparse: global options + one subparser per    │
                     │  command.  Task-backed commands enumerate every  │
                     │  discovered task as its own subparser.           │
                     └──────────────────┬───────────────────────────────┘
                                        │  args.cmd(args)
      ┌───────────────┬─────────────────┼───────────────┬───────────────┬────────────┐
      ▼               ▼                 ▼               ▼               ▼            ▼
   build/          test/            deploy/          flash/         install/      status/
   deploy/         (task-backed commands)                          uninstall/    get/
      │                                                            release/      workspace/
      │  run.run_tasks(selected, all)                               clean, help
      ▼
 ┌─────────────────────────────────────────────────────────────────────────────┐
 │ infrastructure/  — the task engine                                          │
 │   task_importer : YAML  → Task/Job/Artifact/Dependency object graph         │
 │   run           : dependency expansion → cache pruning → multiprocess pool  │
 │   task, job, artifact, dependency, result : the object model                │
 │   *_job.py      : one class per job type (docker-build, yocto-build, …)     │
 └───────────────────────────────┬─────────────────────────────────────────────┘
                                 │ uses
      ┌──────────────────────────┼──────────────────────────┬───────────────────┐
      ▼                          ▼                          ▼                   ▼
 workspace.py              docker.py                    kube.py             common.py
 (component & version   (images, buildx, manifest    (k8s client + helm   (logging, timeouts,
  resolution)            lists, compose, copy-out)    subprocess wrapper)   ssh/scp, paths)
```

### 3.1 Layers

| Layer            | Modules                                              | Responsibility |
| ---------------- | --------------------------------------------------- | -------------- |
| **CLI**          | `cli.py`, `<command>/<command>.py`, `workspacecmd.py` | Argument parsing, command dispatch, result formatting, exit codes |
| **Workspace**    | `workspace.py`                                       | Map component name → source directory; resolve component versions; load release manifests; clone/fetch (`workspace sync`) |
| **Task engine**  | `infrastructure/`                                    | Parse task files, resolve the dependency DAG, prune cached work, run tasks in parallel, collect results |
| **Job types**    | `infrastructure/*_job.py`                            | The actual work: invoke Docker/buildx, drive a Yocto build, run a test container, install a Helm chart |
| **Platform**     | `docker.py`, `kube.py`, `common.py`                  | Reusable wrappers over Docker, Kubernetes/Helm, SSH, logging, and filesystem conventions |

### 3.2 Entry points

- **`artie-tool`** - the console script declared in
  [`pyproject.toml`](../pyproject.toml), pointing at `artietool.cli:main`. This is the
  supported invocation.
- **`artie-tool.py`** - a thin compatibility shim at the repo root that just calls
  `artietool.cli.main`, kept so existing CI jobs and muscle memory keep working.
  TODO: We should probably remove this and update the repo.

### 3.3 `main()` sequence

1. Build the argument parser (`build_parser()`), which pulls in every discovered task as
   a subparser (see §5.3).
2. Parse arguments. Default `--kube-config` to `~/.kube/config.artie`.
3. Configure logging (`common.set_up_logging`) - our logger at the requested level,
   optionally tee'd to a file (`--output`).
4. `workspace.initialize(args)` - resolve the workspace configuration and any release
   manifest **once**, folding in command-line overrides, so everything downstream sees
   one consistent view.
5. Install a `SIGINT` handler that stops any running build containers and wipes scratch
   space before exiting `130`.
6. Dispatch `args.cmd(args)`.
7. Log `"All tasks succeeded"` or `"At least one task did not succeed"` - **CI greps the former string**
   - flush logging, and `exit()` with the command's return code.

## 4. The workspace model

[`workspace.py`](./workspace.py) is the answer to R8–R10. It has no dependency on
`common` (which depends on it), so it can be imported from anywhere in the tool.

### 4.1 `RepoSpec` and the known components

TODO: This section needs to be expanded and referenced. It is important for most developers,
but is currently hidden and only really talked about here as far as I can remember.

```python
@dataclass
class RepoSpec:
    name: str
    url: Optional[str]              # clone URL for when there is no local checkout
    ref: str = "main"               # branch or tag
    path: Optional[str] = None      # explicit local checkout — a development override
    monorepo_subdir: Optional[str]  # subdir of the old monorepo, used only while it exists; TODO: remove
```

`_KNOWN_REPOS` lists the six components and their `ArtieBots` clone URLs. Names are kept
lowercase and hyphen-free so they are easy to spell in `${REPO:<name>}` and in
`ARTIE_REPO_<NAME>` environment variables.

### 4.2 Configuration resolution

`Config` (fields: `workspace`, `channel`, `repos`) is resolved highest-priority-first:

1. **Command line** - `--workspace`, `--repo <name>=<path>` (repeatable), `--channel`
2. **Environment** - `ARTIE_WORKSPACE`, `ARTIE_CHANNEL`, `ARTIE_REPO_<NAME>`
3. **Config file** - `~/.artie/config.yaml`, or `$ARTIE_CONFIG`
4. **Built-in defaults** - the monorepo's own subdirectories ; TODO: Remove

The resolved `Config` is cached per process (`_CACHED`). Because Artie Tool spawns task
processes that do **not** inherit module state (see §6.4), `workspace.initialize(args)`
is called at the top of every such process to rebuild it from `args`.

Example config file (this is exactly what CI writes):

```yaml
workspace: /home/ci
repos:
  ardk:           { path: /home/ci/ArDK }
  artiecli:       { path: /home/ci/ArtieCLI }
  artie00:        { path: /home/ci/Artie00 }
  artietool:      { path: /home/ci/ArtieTool }
```

### 4.3 Resolving a component to a directory

`Config.repo_path(name)`:

1. An explicit `path` - a **development override**.
2. The component's `monorepo_subdir`, *if that directory exists* - the transitional case.  TODO: Remove me
3. Otherwise `<workspace>/<name>` - a clone managed by `workspace sync`.

A development override is sacrosanct: `workspace sync` will never clone over it, fetch it,
or check anything out in it.

### 4.4 `workspace` subcommands ([`workspacecmd.py`](./workspacecmd.py))

- **`workspace status`** - a table of every component: where it resolves to, whether the
  directory exists, whether it is a git checkout, its `HEAD`, whether it is dirty, and
  whether it is a dev override.
- **`workspace sync [names...] [--dry-run]`** - clone missing components, or fetch and
  check out `ref` for existing ones. Skips dev overrides and still-in-monorepo
  components. Refuses to touch a non-git directory that is in the way.

### 4.5 Component versions

`component_version(name)` resolves, in order:

1. A **release manifest** pin, if one is in force (overrides everything - see §8).
2. A `VERSION` file at the component root.
3. An exact git tag on `HEAD` (leading `v` stripped).
4. The short git hash (a development build).
5. `"unversioned"` - the same placeholder the Dockerfiles fall back to, chosen over
   failing a build for want of a label.

### 4.6 Artifact root

`artifacts_root()` is the monorepo root when this is still a monorepo checkout (TODO: remove), and the
workspace directory otherwise - the one place all separately-cloned components have in
common. `build-artifacts/`, `test-results/` and `tmp/` hang off it.

## 5. The task engine

### 5.1 Object model ([`infrastructure/`](./infrastructure/))

See [TASKS.md](./TASKS.md) for the specification.

### 5.2 Task discovery

`task_importer.discover_tasks(kind)` where `kind ∈ {build, test, deploy, flash}`:

- For every component in `workspace.known_repo_names()`, look for
  `<checkout>/.artie/tasks/<kind>-tasks/**/*.yaml`.
- Parse each file into a `Task` object graph inside a
  `workspace.importing_repo(<component>)` context, which makes `${REPO_ROOT}` inside that
  file resolve to that component's checkout.
- **Enforce globally unique names.** Two components defining a `build` task called
  `foo` is a hard error that names both files - because the name is a subcommand.
- An empty YAML file is treated as a not-yet-written placeholder and skipped, not an
  error (R14).

A task may be referenced unambiguously as `<component>:<task>` (e.g.
`ardk:artie-base-image`); `Task.qualified_name` produces this form for diagnostics.

### 5.3 From task file to argparse

Each task-backed command (`build`, `test`, `deploy`, `flash`) calls its `fill_subparser`,
which:

1. Adds the command's own options (`build` adds `--platforms`, `--manifests-only`, …).
2. Adds a subparser for each `all*` class.
3. Adds a subparser **per discovered task**, injecting that task's declared `cli-args`.

Task discovery is **lazy** (`_BUILD_TASKS`/`_TEST_TASKS`/... are populated on first use) so
that a malformed task file in some component cannot break `artie-tool --help`.

### 5.4 Variable substitution

See the variables in the [TASKS.md](./TASKS.md) specification.

## 6. Execution model

`run.run_tasks(args, selected_tasks, all_tasks)` - called by every task-backed command.
`all_tasks` always contains the full set (plus `build` tasks, for `test`/`flash`) so that
cross-component dependencies still resolve even when the run is scoped down.

### 6.1 Pipeline

```
artifact.initialize(args)          # args._artifacts : {task_name: [Artifact]}
        │
_fill_artifacts(all_tasks)         # every artifact computes its `item`
        │
requested = {id(t) for t in selected_tasks}     # remember the caller's actual ask
        │
_update_tasks_based_on_dependencies             # recursively pull in dependency tasks
        │
_mark_tasks_as_cached(requested)                # Artifact.mark_if_cached — disk/registry/cluster
        │
_remove_tasks_based_on_cache(requested)         # drop BuildTasks fully cached *with* their deps
        │
_run_all_multiprocess                           # the scheduler
```

### 6.2 Dependency expansion

`_recurse_dependencies` walks each selected task's `dependencies`, looks up the producing
task in `all_tasks` (`common.find_task_from_name`, which understands `comp:task`),
and appends any not already present. A dependency naming a task that does not exist is a
hard error listing every known task.

### 6.3 Cache pruning

A `BuildTask` is removed from the run when **all** of its artifacts are cached **and**
(recursively) all of its dependency tasks are cached. `--force-build` disables this - but
only for the tasks the caller explicitly selected. Their dependencies are still pulled
from the registry rather than rebuilt, which is what lets one component's CI
build just itself (R12). `--manifests-only` skips cache checks entirely so manifest jobs
always run.

### 6.4 The scheduler

`_run_all_multiprocess`:

- Worker slots = `min(--nprocs, len(tasks))` (default `--nprocs` = CPU count).
- A task is dispatched into a free slot only once every dependency is satisfied -
  either its producing task has finished this run, or the depended-on artifact is already
  marked built (`_check_if_task_is_ready`).
- Each task runs in its own `multiprocessing.Process` wrapped in `TaskWrapper`, which:
  - re-runs `common.set_up_logging(args)` and `workspace.initialize(args)` (a spawned
    child inherits none of the parent's module state on Windows / modern macOS);
  - catches any exception into an `ErrorTaskResult`;
  - **verifies the result is picklable** before putting it on the queue - an unpicklable
    object would hang the queue's background pickling thread rather than raise, so a
    plain-string error result is substituted if needed.
- Results come back over a `multiprocessing.Queue`; the parent folds each task's
  artifacts into `args._artifacts` so later tasks can see them.
- `--fail-fast` stops dispatching on the first failure and drains the workers still
  running.

### 6.5 Results

`JobResult` (name, success, error, artifacts) → aggregated into `TaskResult` (success if
every job succeeded and no `TestResult` is `FAIL`). `ErrorTaskResult` covers a task that
died before returning anything. All render both a coloured one-line summary and a verbose
form with full tracebacks (the latter goes to log files and the `test-results/` folder).

### 6.6 Cleanup and interruption (R13)

- The `SIGINT` handler and each command's `finally`-style cleanup call
  `docker.clean_docker_containers()` (which reads cidfiles left in scratch space to find
  and stop stray containers) and `common.clean_build_stuff()` (wipe scratch).
- `common.manage_timeout` runs a callable in a `PropagatingThread` with a cooperative
  `stop_event`, waits `timeout_s`, and on timeout gives the thread a grace period to
  tear its own Docker resources down before raising `TimeoutError`.

## 7. Job types

### 7.1 Build jobs

| Job                             | What it does |
| ------------------------------- | ------------ |
| `docker-build`                  | `docker build` or `docker buildx build`. Copies resolved dependency files into `<context>/tmp/`, threads dependency artifacts through `--build-arg`, tags the image with the owning component's version + `-<arch>` suffix. Honours `--platforms` (skip other arches) and `--manifests-only` (skip builds). |
| `file-transfer-from-container`  | Runs a just-built image as a container and copies firmware files out (`docker cp` via a cidfile). Tag-stamps the filenames. Skips gracefully when the image is a foreign architecture but the files are already present (attached CI workspace). |
| `docker-manifest`               | Assembles a multi-arch manifest list from per-arch images with `docker buildx imagetools create`. |
| `yocto-build`                   | Clones a recipe repo and a set of layers, runs a setup script, `bitbake`s the target (`${YOCTO_IMAGE}`), runs a post-build script, copies the `.img` to the artifact folder. Linux-only. |

`docker.py` contains the supporting machinery for build jobs: image-name construction/parsing (careful
about the "port vs git-hash" ambiguity in `<repo>:<tag>`), a per-image per-arch registry
build cache (`--cache-from`/`--cache-to` on a `buildcache-<arch>` ref), build retries with
backoff, `buildx` driver detection (a container driver can't see locally-built base
images without a registry), and compose up/down.

### 7.2 Test jobs

All test jobs run `setup → steps → teardown` and turn each step into a `TestResult`
(`SUCCESS` / `FAIL` / `DID_NOT_RUN`). A failing step marks the rest of its suite
`DID_NOT_RUN` unless `--force-completion`.

| Job                               | Shape |
| --------------------------------- | ----- |
| `single-container-sanity-suite`   | Run a container to completion; pass if it doesn't error or time out. |
| `single-container-pytest-suite`   | Run a suite once in a container; scrape its output for a recognised per-test line. |
| `single-container-cli-suite`      | Start a long-running DUT container; for each test, run an `artie-cli` container against it and assert on `expected-outputs` / `unexpected-outputs` in either container's logs. |
| `docker-compose-test-suite`       | Bring up a compose project (from the in-package `compose-files/`); run `artie-cli` commands (single or parallel) against it, with optional setup/teardown commands. |
| `hardware-test-suite`             | See below. |

**Hardware tests** are special. Every selected HW test task is `combine()`d into one
`HardwareTestTask` with one job, so exactly one Kubernetes Job runs regardless of how
many tests were chosen. `setup()` synthesizes a shell script (each test piped through
`interpret_test_output.py`) and mounts it plus the interpreter into a stock `artie-cli`
image via two ConfigMaps; the Job's pass/fail is the script's exit code. `teardown()`
deletes the Job and ConfigMaps unless `--skip-teardown`.

Test output is written to a timestamped subfolder of `test-results/`, and - with
`--junit-xml` - to a JUnit XML file with one `<testsuite>` per task and one `<testcase>`
per `TestResult`.

### 7.3 Flash and deploy jobs

- **`flash-yocto-image`** - writes a `yocto-image` artifact (or a hard-coded path) to
  the `--device` block device.
- **`add`** (deploy) — installs/upgrades a Helm chart via the `helm` binary
  (`kube.py`). The chart path is resolved relative to the component that owns the deploy
  task (R9). Determines the target Artie from the cluster if `--artie-name` is not given;
  under a release manifest, passes each image's tag through per-image
  (`--set imageTags.<image>=<version>`) since the images do not share a tag. `--delete`
  uninstalls instead.

`DeploymentConfigurations` names the standard charts: `artie-base`, `artie-reference`,
`artie-teleop`, `artie-demo`, `artie-custom`.

## 8. Versioning and release manifests

`artie-tool release manifest --release 2026.3 --manifest-out artie-release.yaml`
inspects every component in the workspace and writes:

```yaml
apiVersion: v1
release: "2026.3"
generated: "2026-03-01T12:00:00+00:00"
components:
  ardk:     { version: 1.4.0, commit: 9f2c1ab, repository: https://github.com/ArtieBots/ArDK.git }
  artie00:  { version: 0.9.2, commit: 3ab77e0, repository: https://github.com/ArtieBots/Artie00.git }
  # ...
images:                       # flattened: image base name → version, for Helm to consume
  artie-eyebrow-driver: 1.4.0
  artie-cli:            1.4.0
```

Passing `--release-file artie-release.yaml` to any command loads it in
`workspace.initialize` and pins every component version. A build then tags images
with the pinned versions; a deploy sets per-image tags from the manifest's `images`
section. The manifest is the thing to cite in a paper, pin a deployment to, or hand
someone to reproduce a result.

The broader Artie "Release" concept (BOM + firmware + Yocto + charts + docs behind a
code name like *Artie Aardvark*) is described in
[docs/contributing/release-process.md](../docs/contributing/release-process.md); the
manifest is its software-versions core.

## 9. Cluster provisioning and inspection

These commands do not use the task engine; they talk to a physical Artie over SSH
(`fabric`, via `common.ssh`/`scp_*`) and to the cluster through `kube.py` (the official
`kubernetes` client plus `helm` as a subprocess). Hardware and Kubernetes specifications
come from the `artie-tooling` package (`hw_config`, `kubespec`).

| Command             | Summary |
| ------------------- | ------- |
| `install`           | Join an Artie's SBCs to the K3s cluster: push a K3s config, restart the agent, generate the controller node's CA and sign the Artie API server certificate, label/taint nodes, and create a hardware-metadata ConfigMap and cert Secret. Driven by the Artie's `--artie-type-file` HW config. |
| `uninstall`         | Remove an Artie's nodes from the cluster, disable the K3s agent on the hardware, delete its namespace. `--cluster-only` skips the on-hardware half. |
| `status <kind>`     | `nodes` / `pods` / `mcus` / `sensors` / `actuators`. `--list` to enumerate, `--json` for machine-readable output (schema in [status/status-command-api.md](./status/status-command-api.md)). |
| `get hw-config`     | Dump the Artie's hardware configuration (`--json` / `--yaml`; schema in [get/get-command-api.md](./get/get-command-api.md)). |

## 11. Extending Artie Tool

This is a best-effort list of stuff that needs to get done when extending Artie Tool.
It is not authoritative - as always, check the actual code.

- **New buildable/testable thing** - add a YAML task file under the owning component's
  `.artie/tasks/<kind>-tasks/`. No code change in Artie Tool should usually
  be needed. See [TASKS.md](./TASKS.md).
- **New job type** - add a `Job` subclass in `infrastructure/<name>_job.py`, an
  `_import_<name>_job` parser in `task_importer.py`, and a `case` in the relevant
  `_import_<kind>_task`. Document the schema in `TASKS.md`.
- **New artifact type** - add an `Artifact` subclass (implement `fill_item` and
  `mark_if_cached`) and a `case` in `_import_artifacts`.
- **New top-level command** - add a package with a `fill_subparser` and a `cmd`
  function, and register it in `cli.build_parser`.
