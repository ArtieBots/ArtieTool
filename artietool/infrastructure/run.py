"""
This module contains the actual machinery for running tasks.
"""
from . import artifact
from . import result
from . import task
from .. import common
from .. import workspace
from typing import List
import multiprocessing
import pickle
import traceback

class TaskWrapper:
    def __init__(self, func, q: multiprocessing.Queue, worker_index: int):
        self._func = func
        self._q = q
        self._worker_index = worker_index

    def __call__(self, args):
        common.set_up_logging(args)
        # A spawned child re-imports every module with none of the parent's state, so it
        # has to rebuild the workspace configuration and release pinning from args.
        workspace.initialize(args)
        try:
            res = self._func(args)
        except Exception as e:
            name = multiprocessing.current_process().name
            res = result.ErrorTaskResult(name=name, error=e, partial_results=self._func.results if hasattr(self._func, 'results') else None)
            if args.enable_error_tracing:
                common.error(f"Error running task {name}: {''.join(traceback.format_exception(e))}")
        common.info("Putting result onto queue")
        # Queue.put() pickles in a background thread, so an unpicklable result would
        # hang the whole run rather than raise. Verify picklability up front and fall
        # back to a plain-string error result if needed.
        try:
            pickle.dumps(res)
        except Exception as e:
            name = multiprocessing.current_process().name
            common.error(f"Cannot pickle the result object for task {name}; substituting an error result: {e}")
            res = result.ErrorTaskResult(name=name, error=Exception(f"Task result could not be pickled: {e!r}"))
        self._q.put((self._worker_index, res))

def _task_has_already_been_run(task_name: str, tasks_we_have_run_so_far) -> bool:
    """
    Returns whether the task with `task_name` is found in `tasks_we_have_run_so_far`.
    """
    for t in tasks_we_have_run_so_far:
        if task_name == t.name:
            return True
    return False

def _check_if_task_is_ready(args, t: task.Task, tasks_we_have_run_so_far):
    """
    Check if the given task `t` is ready to run.
    """
    # If this task has no dependencies, it is ready to go
    if not t.dependencies:
        common.info(f"Found a ready task: {t.name}")
        return True

    # Otherwise, we have to check each of this task's dependencies
    # to see if they have been run
    for dep in t.dependencies:
        depname = dep.producing_task_name
        artifact_name = dep.artifact_name

        # If we are depending on an artifact, check if it is built
        if artifact_name and artifact.is_built(args, depname, artifact_name):
            # If it is, move onto the next dependency
            continue

        # If it isn't, or if we only depend on the task, not an artifact,
        # check if depname has run already.
        if not _task_has_already_been_run(depname, tasks_we_have_run_so_far):
            # If the dependency has not run, we are waiting for it to run. We can't run this task yet.
            return False

        if artifact_name:
            # We couldn't find `artifact_name` in the built artifacts, but `depname` has already run.
            # This is probably an error state, but to prevent hanging, let's ignore this and warn the user.
            common.warning(f"Task {t.name} depends on {depname}'s {artifact_name} artifact, but even though {depname} has run, {artifact_name} is not marked as built.")
    return True

def _check_tasks_against_dependencies(args, tasks, tasks_we_have_run_so_far):
    """
    Check each task against args._artifacts to see
    if anything is ready to run. If so, return the index of it.
    If nothing is found, return None.
    """
    for i, t in enumerate(tasks):
        if _check_if_task_is_ready(args, t, tasks_we_have_run_so_far):
            return i

    # Couldn't find one
    return None

def _collect_single_task_result(args, workers, q, results, tasks_we_ran):
    """
    Collect a single task result from the workers.
    """
    worker_index, result = q.get()
    results.append(result)
    workers[worker_index][0].join()
    task_we_ran = workers[worker_index][1]
    tasks_we_ran.append(task_we_ran)
    workers[worker_index] = None
    # Append artifacts to args so that dependent tasks can access them
    artifact.add_artifacts_from_result(args, result)
    common.info(f"Task {result.name} finished.")

def _collect_remaining_results_on_failure(args, workers, q, results, tasks_we_ran):
    """
    Collect results from all remaining workers when a failure has occurred
    and --fail-fast is enabled.
    """
    while any(worker is not None for worker in workers):
        _collect_single_task_result(args, workers, q, results, tasks_we_ran)

def _run_all_multiprocess(args, tasks):
    """
    Run the given `tasks`, each with `args` in parallel, using however many
    maximum processes have been specified in `args` (which may be 1).
    """
    ntasks = len(tasks)
    results = []
    workers = [None for _ in range(min(args.nprocs, ntasks))]
    q = multiprocessing.Queue()
    tasks_we_ran = []
    while len(results) != ntasks:
        have_capacity = None in workers
        still_work_to_do = len(tasks) > 0
        if args.fail_fast and not all(r.success for r in results if r is not None):
            common.error("A task has failed and --fail-fast is enabled. Aborting remaining tasks.")
            _collect_remaining_results_on_failure(args, workers, q, results, tasks_we_ran)
            break

        if have_capacity and still_work_to_do:
            task_ready_index = _check_tasks_against_dependencies(args, tasks, tasks_we_ran)
        else:
            task_ready_index = None

        if have_capacity and still_work_to_do and task_ready_index is not None:
            # Create a new worker to do some work
            worker_index = workers.index(None)
            task_to_do = tasks.pop(task_ready_index)
            p = multiprocessing.Process(target=TaskWrapper(task_to_do, q, worker_index), args=(args,), name=task_to_do.name, daemon=True)
            workers[worker_index] = (p, task_to_do)
            workers[worker_index][0].start()
        else:
            # Otherwise, sleep until at least one worker is done
            # When that worker is done, collect its results and terminate the worker process
            _collect_single_task_result(args, workers, q, results, tasks_we_ran)

    return results, tasks_we_ran

def _recurse_dependencies(args, t: task.Task, remaining_tasks: List[task.Task], updated_tasks: List[task.Task], all_tasks: List[task.Task]):
    if t.dependencies is not None:
        for dep in t.dependencies:
            name = dep.producing_task_name
            dep_task = common.find_task_from_name(name, all_tasks)
            if dep_task is None:
                msg = f"Task {t.name} depends on a task named {name}, but no such task exists. Check the task's dependencies for typos. All tasks: {[tsk.name for tsk in all_tasks]}"
                common.error(msg)
                raise ValueError(msg)
            elif dep_task in remaining_tasks or dep_task in updated_tasks:
                # Duplicate
                continue
            else:
                remaining_tasks.append(dep_task)

    updated_tasks.append(t)

    if not remaining_tasks:
        return updated_tasks
    else:
        return _recurse_dependencies(args, remaining_tasks[0], remaining_tasks[1:] if len(remaining_tasks) > 1 else [], updated_tasks, all_tasks)

def _update_tasks_based_on_dependencies(args, tasks: List[task.Task], all_tasks: List[task.Task]):
    """
    Update the list of tasks and return it, based on required tasks for fulfilling
    needed dependencies.
    """
    common.info("Scanning dependencies...")
    if not tasks:
        components = getattr(args, "component", None)
        msg = "No tasks to run."
        if components:
            paths = ", ".join(f"{c}={workspace.repo_path(c)}" for c in components if c in workspace.known_repo_names())
            msg += f" No tasks were found for --component {' '.join(components)}; looked in: {paths}. Check that the checkout is there (pass --repo <name>=<path> if it is somewhere else) and has a .artie/tasks directory."
        common.error(msg)
        raise ValueError(msg)

    updated_task_list = _recurse_dependencies(args, tasks[0], tasks[1:] if len(tasks) > 1 else [], [], all_tasks)
    return updated_task_list

def _recurse_check_if_cached(args, t: task.Task, all_tasks: List[task.Task]) -> bool:
    if not isinstance(t, task.BuildTask):
        return False
    elif not t.cached(args):
        return False
    elif not t.dependencies:
        return True
    else:
        deptasks = [common.find_task_from_name(d.producing_task_name, all_tasks) for d in t.dependencies]
        return all([_recurse_check_if_cached(args, deptask, all_tasks) for deptask in deptasks])

def _remove_tasks_based_on_cache(args, tasks: List[task.Task], all_tasks: List[task.Task], requested=None):
    """
    Remove tasks if they are Build Tasks and if their
    artifacts have already been built AND all of their dependencies
    have also been built, unless --force-build is in `args`.

    `requested` is the set of tasks the caller selected. Under --force-build those are
    always kept, but a dependency that is already available is still dropped - otherwise
    building one component would rebuild everything it stands on.
    """
    if args.force_build and requested is None:
        common.info("--force-build detected. Skipping cache checks.")
        return tasks
    elif getattr(args, 'manifests_only', False):
        common.info("--manifests-only detected. Skipping cache checks so that manifest jobs always run.")
        return tasks
    else:
        common.info("Removing tasks based on cache...")

    ret = []
    for t in tasks:
        if args.force_build and id(t) in (requested or set()):
            common.info(f"Task {t.name} was explicitly requested and --force-build was given. Rebuilding.")
            ret.append(t)
            continue

        if _recurse_check_if_cached(args, t, all_tasks):
            common.info(f"Task {t.name} cached. No need to re-run. Use --force-build to override.")
        else:
            ret.append(t)
    return ret

def _fill_artifacts(args, tasks: List[task.Task]):
    """
    Ask each task to fill each of its artifacts' values, though
    their build flags will still be False.
    """
    common.info("Filling in artifact values based on CLI args...")
    for t in tasks:
        t.fill_artifacts_at_runtime(args)
    return tasks

def _mark_tasks_as_cached(args, tasks: List[task.Task], requested=None) -> List[task.Task]:
    """
    Ask each task to mark its artifacts as built if they are already built,
    unless --force-build has been passed.

    Under --force-build, the tasks the caller selected are deliberately left unmarked so
    that they rebuild, while their dependencies are still checked - which is what lets a
    dependency be pulled from the registry instead of rebuilt.
    """
    if args.force_build and requested is None:
        return tasks

    if getattr(args, 'manifests_only', False):
        # Every build job is skipped in this mode, so there is nothing to check - and checking
        # would pull every per-arch image onto this machine for no reason.
        return tasks

    common.info("Checking which tasks are cached...")
    for t in tasks:
        if args.force_build and id(t) in (requested or set()):
            continue
        t.mark_if_cached(args)
    return tasks

def run_tasks(args, tasks: List[task.Task], all_tasks: List[task.Task]):
    """
    Runs the given list of tasks by first scanning for dependencies and adding to the task list
    based on the results.

    Returns the Results list and the actual tasks that were run (which may not match `tasks`, due to
    cached items and dependencies).
    """
    # Allow tasks to retrieve artifacts from other tasks
    artifact.initialize(args)

    # ask all tasks to fill their artifacts
    all_tasks = _fill_artifacts(args, all_tasks)

    # Remember what the caller actually asked for, before dependencies are pulled in.
    # --force-build applies to these and not to their dependencies: a pipeline that
    # rebuilds its own component should still take everything upstream from the registry
    # rather than rebuilding the world.
    requested = {id(t) for t in tasks}

    # add dependency tasks
    tasks = _update_tasks_based_on_dependencies(args, tasks, all_tasks)

    # check each item for cached
    tasks = _mark_tasks_as_cached(args, tasks, requested)

    # remove tasks if they are cached AND all of their dependencies are cached
    tasks = _remove_tasks_based_on_cache(args, tasks, all_tasks, requested)

    if not tasks:
        common.info("Nothing to do.")
    else:
        common.info(f"Updated task list: {tasks}")

    results, tasks_we_ran = _run_all_multiprocess(args, tasks)

    if None in results:
        common.error("At least one task returned None instead of a Result object. This is a programmer error.")
        results = [r for r in results if r is not None]

    return results, tasks_we_ran
