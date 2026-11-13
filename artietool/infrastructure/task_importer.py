from . import artifact
from . import dependency
from . import deploy_job
from . import docker_build_job
from . import docker_compose_test_suite_job
from . import docker_manifest_job
from . import file_transfer_from_container_job
from . import flash_yocto_image_job
from . import hardware_test_job
from . import scriptdefs
from . import single_container_cli_suite_job
from . import single_container_pytest_suite_job
from . import single_container_sanity_suite_job
from . import test_job
from . import yocto_build_job
from . import task
from .. import common
from .. import workspace
from dataclasses import dataclass
from enum import StrEnum
from enum import unique
from typing import Dict
from typing import List
from typing import Tuple
import glob
import os
import re
import sys
import yaml

@unique
class TaskTypes(StrEnum):
    """
    These are the available types of tasks.
    """
    BUILD = "build"
    TEST = "test"
    FLASH = "flash"
    RELEASE = "release"
    DEPLOY = "deploy"

@dataclass
class CLIArg:
    """
    CLI Arg from YAML.
    """
    name: str
    arg_help: str
    default_val: str
    choices: List[str] = None
    action: str = None
    arg_type: type = None

@dataclass
class TaskHeader:
    """
    Preamble common to each Task.
    """
    task_name: str
    labels: str
    dependencies: List[dependency.Dependency]
    artifacts: List[artifact.Artifact]
    cli_args: List[CLIArg]

def _replace_variables(s: str, fpath: str, key_value_pairs:Dict=None, incomplete_ok=False) -> str|dependency.Dependency:
    """
    Replace any variables with their correct values.
    We can handle:
    - REPO_ROOT
    - GIT_TAG

    Other often used variables are:
    - DUT
    - CLI

    which (if they are expected to be found) must be given, along with their values in the `key_value_pairs` args

    We can also handle any other variables if they are passed in via `key_value_pairs`.

    If `incomplete_ok` is True, we will not raise an error if some variables are not found in `key_value_pairs`.
    """
    if issubclass(type(s), dependency.Dependency):
        return s
    elif s is None:
        return None

    s = str(s)

    if '${DUT}' in s:
        if 'DUT' not in key_value_pairs:
            raise ValueError(f"No 'DUT' found in key_value_pairs {key_value_pairs}. This means either that ${{DUT}} is not allowed in this context in {fpath} or that this is a programmer error.")

        if issubclass(type(key_value_pairs['DUT']), dependency.Dependency):
            s = key_value_pairs['DUT']
            return s
        else:
            s = s.replace("${DUT}", key_value_pairs['DUT'])

    if '${CLI}' in s:
        if 'CLI' not in key_value_pairs:
            raise ValueError(f"No 'CLI' found in key_value_pairs {key_value_pairs}. This means either that ${{CLI}} is not allowed in this context in {fpath} or that this is a programmer error.")
        if issubclass(type(key_value_pairs['CLI']), dependency.Dependency):
            s = key_value_pairs['CLI']
            return s
        else:
            s = s.replace("${CLI}", key_value_pairs['CLI'])

    try:
        s = common.replace_vars_in_string(s, key_value_pairs, incomplete_ok=incomplete_ok)
    except KeyError as e:
        raise KeyError(f"While replacing variables in string '{s}' in {fpath}, got error: {e}")

    return s

def _validate_dict(config: Dict, key: str, val=None, keyerrmsg=None, valerrmsg=None):
    """
    Raises a `KeyError` if we can't find `key` in `config`.
    If `val` is non-None, we check to make sure that
    `config[key] == val`, raising a ValueError if not.
    In either case, if `errmsg` is non-None, we use that as the message
    in the exception, otherwise we use a generic error message.
    """
    if key not in config:
        msg = keyerrmsg if keyerrmsg is not None else f"Cannot find {key} in configuration"
        raise KeyError(msg)

    if val is not None and config[key] != val:
        msg = valerrmsg if valerrmsg is not None else f"config[{key}] != {val} in configuration"
        raise ValueError(msg)

def _import_single_dependency(config: Dict, fpath: str, key_value_pairs=None) -> dependency.Dependency:
    _validate_dict(config, 'dependency', keyerrmsg=f"Found an unexpected configuration when looking for 'dependency' in {fpath}")
    dep = config['dependency']
    _validate_dict(dep, 'name', keyerrmsg=f"No 'name' key found in dependency in {fpath}")
    _validate_dict(dep, 'producing-task', keyerrmsg=f"No 'producing-task' key found in dependency in {fpath}")
    matchexpr = dep.get('match', None)
    return dependency.Dependency(_replace_variables(dep['producing-task'], fpath, key_value_pairs), _replace_variables(dep['name'], fpath, key_value_pairs), matchexpr=matchexpr)

def _import_cli_args(config: Dict, fpath: str) -> List[CLIArg]:
    cli_args_list = config.get('cli-args', [])
    cli_args = []
    for arg_def in cli_args_list:
        _validate_dict(arg_def, 'name', keyerrmsg=f"No 'name' key found in one of the 'cli-args' definitions in {fpath}")
        name = _replace_variables(arg_def['name'], fpath)
        default_val = arg_def.get('default', None)
        arg_help = arg_def.get('help', None)
        choices = arg_def.get('choices', None)
        action = arg_def.get('action', None)
        arg_type = arg_def.get('type', None)
        cli_args.append(CLIArg(
            name=name,
            default_val=_replace_variables(default_val, fpath) if default_val is not None else None,
            choices=[_replace_variables(choice, fpath) for choice in choices] if choices is not None else None,
            arg_help=_replace_variables(arg_help, fpath) if arg_help is not None else None,
            action=_replace_variables(action, fpath) if action is not None else None,
            arg_type=_replace_variables(arg_type, fpath) if arg_type is not None else None,
        ))
    return cli_args

def _import_artifacts_list(config: Dict, fpath: str, header_artifacts: List[artifact.Artifact]) -> List[artifact.Artifact]:
    """A list of artifacts that are names which refer to already imported artifacts."""
    def _get_artifact_from_name(name):
        for art in header_artifacts:
            if art.name == name:
                return art
        raise ValueError(f"'artifacts' list is asking for {name}, but can't find that artifact in the list of so-far imported artifacts: {header_artifacts}.")
    artifact_list = config.get('artifacts', [])
    artifacts = []
    for artname in artifact_list:
        art = _get_artifact_from_name(artname)
        artifacts.append(art)
    return artifacts

def _import_artifacts(config: Dict, fpath: str) -> List[artifact.Artifact]:
    artifact_list = config.get('artifacts', [])
    if artifact_list is None:
        artifact_list = []

    artifacts = []
    for artdef in artifact_list:
        _validate_dict(artdef, 'name', keyerrmsg=f"No 'name' key found in one of the 'artifacts' definitions in {fpath}")
        _validate_dict(artdef, 'type', keyerrmsg=f"No 'type' key found in one of the 'artifacts' definitions in {fpath}")
        artifact_name = _replace_variables(artdef['name'], fpath)
        producing_task_name = _replace_variables(config['name'], fpath)
        match artdef['type']:
            case 'yocto-image':
                art = artifact.YoctoImageArtifact(artifact_name, producing_task_name)
            case 'docker-image':
                art = artifact.DockerImageArtifact(artifact_name, producing_task_name)
            case 'docker-manifest':
                art = artifact.DockerManifestArtifact(artifact_name, producing_task_name)
            case 'fw-files':
                art = artifact.FilesArtifact(artifact_name, producing_task_name)
            case 'helm-chart':
                art = artifact.HelmChartArtifact(artifact_name, producing_task_name)
            case _:
                raise KeyError(f"Unrecognized Artifact type '{artdef['type']}' in {fpath}")
        artifacts.append(art)
    return artifacts

def _import_dependencies(config: Dict, fpath: str) -> List[dependency.Dependency]:
    dep_list = config.get('dependencies', [])
    if dep_list is None:
        dep_list = []

    for depdef in dep_list:
        if len(depdef.keys()) != 1 or len(depdef.values()) != 1:
            raise ValueError(f"'dependencies' section is mis-configured in {fpath}. Should be a list of <producing-task-name>: <artifact-name>")

    deps = []
    for depdef in dep_list:
        producing_task_name, artifact_name = [item for item in depdef.items()][0]  # Already asserted there should be exactly one item pair
        dep = dependency.Dependency(_replace_variables(producing_task_name, fpath), _replace_variables(artifact_name, fpath))
        deps.append(dep)
    return deps

def _import_labels(config: Dict, fpath: str) -> List[task.Labels]:
    label_list = config.get('labels', [])
    if label_list is None:
        label_list = []

    labels = []
    allowed_labels = set([label.value for label in task.Labels])
    for label in label_list:
        if label in allowed_labels:
            labels.append(label)
        else:
            raise ValueError(f"Unrecognized label '{label}' in 'labels' section of {fpath}")

    return labels

def _import_task_header(config: Dict, fpath: str) -> TaskHeader:
    _validate_dict(config, 'name')
    return TaskHeader(
        task_name=_replace_variables(config['name'], fpath),
        labels=_import_labels(config, fpath),
        dependencies=_import_dependencies(config, fpath),
        artifacts=_import_artifacts(config, fpath),
        cli_args=_import_cli_args(config, fpath),
    )

def _import_dependency_files(job_def: Dict, fpath: str) -> List[dependency.Dependency | str]:
    if 'dependency-files' not in job_def:
        return []

    depfiles = []
    depconfigs = job_def['dependency-files']
    for depconf in depconfigs:
        if type(depconf) == dict:
            dep = _import_single_dependency(depconf, fpath)
        else:
            dep = _replace_variables(depconf, fpath)
        depfiles.append(dep)
    return depfiles

def _import_build_args(job_def: Dict, fpath: str) -> List[docker_build_job.DockerBuildArg]:
    if 'build-args' not in job_def:
        return []

    args = []
    build_args_def = job_def['build-args']
    for build_arg in build_args_def:
        assert len([k for k in build_arg.keys()]) == 1, f"build-arg is misconfigured: {build_arg} in {fpath}"
        key, value = [(k, v) for k, v in build_arg.items()][0]
        if type(value) == dict:
            dep = _import_single_dependency(value, fpath)
            args.append(docker_build_job.DockerBuildArg(_replace_variables(key, fpath), dep))
        else:
            args.append(docker_build_job.DockerBuildArg(_replace_variables(key, fpath), _replace_variables(value, fpath)))
    return args

def _import_buildx_and_platform(job_def: Dict, fpath) -> Tuple[str, str]:
    buildx = job_def.get('buildx', False)
    if buildx:
        _validate_dict(job_def, 'platform', keyerrmsg=f"Could not find 'platform' even though 'buildx' was set to true. Please specify the platform to build for if using buildx. Docker-build job found in {fpath}")
    platform = job_def.get('platform', None)
    return buildx, platform

def _import_docker_build_job(job_def: Dict, fpath: str, header: TaskHeader) -> docker_build_job.DockerBuildJob:
    _validate_dict(job_def, 'artifacts', keyerrmsg=f"Could not find 'artifacts' section in docker-build job in {fpath}")
    _validate_dict(job_def, 'img-base-name', keyerrmsg=f"Could not find 'img-base-name' section in docker-build job in {fpath}")
    _validate_dict(job_def, 'dockerfile-dpath', keyerrmsg=f"Could not find 'dockerfile-dpath' section in docker-build job in {fpath}")
    artifacts = _import_artifacts_list(job_def, fpath, header.artifacts)
    img_base_name = _replace_variables(job_def['img-base-name'], fpath)
    buildx, platform = _import_buildx_and_platform(job_def, fpath)
    dockerfile_dpath = _replace_variables(job_def['dockerfile-dpath'], fpath)
    dockerfile = _replace_variables(job_def.get('dockerfile', "Dockerfile"), fpath)
    build_context = _replace_variables(job_def.get('build-context', '.'), fpath)
    dependency_files = _import_dependency_files(job_def, fpath)
    build_args = _import_build_args(job_def, fpath)
    ret = docker_build_job.DockerBuildJob(
        artifacts=artifacts,
        img_base_name=img_base_name,
        dockerfile_dpath=dockerfile_dpath,
        buildx=buildx,
        dockerfile=dockerfile,
        build_context=build_context,
        dependency_files=dependency_files,
        build_args=build_args,
        platform=platform,
    )
    return ret

def _import_file_transfer_from_container_job(job_def: Dict, fpath: str, header: TaskHeader) -> file_transfer_from_container_job.FileTransferFromContainerJob:
    _validate_dict(job_def, 'artifacts', keyerrmsg=f"Could not find 'artifacts' section in file-transfer-from-container job in {fpath}")
    _validate_dict(job_def, 'image', keyerrmsg=f"Could not find 'image' section in file-transfer-from-container job in {fpath}")
    _validate_dict(job_def, 'fw-files-in-container', keyerrmsg=f"'fw-files-in-container' section missing from file-transfer-from-container job in {fpath}")
    artifacts = _import_artifacts_list(job_def, fpath, header.artifacts)
    image = _import_single_dependency(job_def['image'], fpath) if type(job_def['image']) == dict else job_def['image']
    fw_files_in_container = [_replace_variables(f, fpath) for f in job_def['fw-files-in-container']]
    return file_transfer_from_container_job.FileTransferFromContainerJob(
        artifacts=artifacts,
        image=image,
        fw_files_in_container=fw_files_in_container,
    )

def _import_layer_list(layers_def: List[Dict], fpath: str) -> List[yocto_build_job.YoctoLayer]:
    layers = []
    for layer_name_and_def in layers_def:
        # Layer name and def is a dict of the form { <layer-name>: { ...layer-def... } }
        # So get the first (and only) key and value
        name, layer_def = [item for item in layer_name_and_def.items()][0]

        _validate_dict(layer_def, 'url', keyerrmsg=f"Could not find 'url' in one of the 'layers' definitions in yocto-build-job in {fpath}")
        url = _replace_variables(layer_def['url'], fpath)
        tag = _replace_variables(layer_def['tag'], fpath) if 'tag' in layer_def else None
        layers.append(yocto_build_job.YoctoLayer(name=name, url=url, tag=tag))
    return layers

def _import_script_definition(script_def: Dict|str, fpath: str) -> scriptdefs.ScriptDefinition:
    if type(script_def) == str:
        # Inlined script
        inline_script_contents = _replace_variables(script_def, fpath, incomplete_ok=True)
        return scriptdefs.ScriptDefinition(inline_script=inline_script_contents)
    elif 'cmd' in script_def:
        # Inlined script, potentially with args
        cmd = _replace_variables(script_def['cmd'], fpath, incomplete_ok=True)
        args = [_replace_variables(arg, fpath, incomplete_ok=True) for arg in script_def.get('args', [])]
        return scriptdefs.ScriptDefinition(inline_script=cmd, args=args)
    else:
        # Script from file
        _validate_dict(script_def, 'script-path', keyerrmsg=f"Could not find 'script-path' or 'cmd' in script definition in {fpath}")
        script_path = _replace_variables(script_def['script-path'], fpath, incomplete_ok=True)
        args = []
        for arg in script_def.get('args', []):
            if isinstance(arg, dict):
                for k, v in arg.items():
                    args.append({_replace_variables(k, fpath, incomplete_ok=True): _replace_variables(v, fpath, incomplete_ok=True)})
            else:
                args.append(_replace_variables(arg, fpath, incomplete_ok=True))
        return scriptdefs.ScriptDefinition(script_path=script_path, args=args)

def _import_yocto_build_job(job_def: Dict, fpath: str, header: TaskHeader) -> yocto_build_job.YoctoBuildJob:
    _validate_dict(job_def, 'artifacts', keyerrmsg=f"Could not find 'artifacts' section in 'yocto-build-job' in {fpath}")
    _validate_dict(job_def, 'repo', keyerrmsg=f"Could not find 'repo' section in 'yocto-build-job' in {fpath}")
    _validate_dict(job_def, 'repo-name', keyerrmsg=f"Could not find 'repo_name' section in 'yocto-build-job' in {fpath}")
    _validate_dict(job_def, 'layers', keyerrmsg=f"Could not find 'layers' section in 'yocto-build-job' in {fpath}")
    _validate_dict(job_def, 'setup-script', keyerrmsg=f"Could not find 'setup-script' section in 'yocto-build-job' in {fpath}")
    _validate_dict(job_def, 'build-cmd', keyerrmsg=f"Could not find 'build-cmd' section in 'yocto-build-job' in {fpath}")
    _validate_dict(job_def, 'post-script', keyerrmsg=f"Could not find 'post-script' section in 'yocto-build-job' in {fpath}")
    _validate_dict(job_def, 'binary-fname', keyerrmsg=f"Could not find 'binary-fname' section in 'yocto-build-job' in {fpath}")
    artifacts = _import_artifacts_list(job_def, fpath, header.artifacts)
    repo = _replace_variables(job_def['repo'], fpath)
    repo_name = _replace_variables(job_def['repo-name'], fpath)
    layers = _import_layer_list(job_def['layers'], fpath)
    setup_script = _import_script_definition(job_def['setup-script'], fpath)
    build_cmd = _import_script_definition(job_def['build-cmd'], fpath)
    post_script = _import_script_definition(job_def['post-script'], fpath)
    binary_fname = _replace_variables(job_def['binary-fname'], fpath, incomplete_ok=True)
    return yocto_build_job.YoctoBuildJob(
        artifacts=artifacts,
        repo=repo,
        repo_name=repo_name,
        layers=layers,
        setup_script=setup_script,
        build_cmd=build_cmd,
        post_script=post_script,
        binary_fname=binary_fname,
    )

def _import_manifest_images(images: List[Dict|str], fpath: str) -> List[dependency.Dependency | str]:
    ret = []
    for img in images:
        if type(img) == dict:
            ret.append(_import_single_dependency(img, fpath))
        else:
            ret.append(_replace_variables(img, fpath))
    return ret

def _import_docker_manifest_job(job_def: Dict, fpath: str, header: TaskHeader) -> docker_manifest_job.DockerManifestJob:
    _validate_dict(job_def, 'artifacts', keyerrmsg=f"Could not find 'artifacts' section in 'docker-manifest' job in {fpath}")
    _validate_dict(job_def, 'images', keyerrmsg=f"Could not find 'images' section in 'docker-manifest' job in {fpath}")
    _validate_dict(job_def, 'img-base-name', keyerrmsg=f"Could not find 'img-base-name' section in 'docker-manifest' job in {fpath}")
    artifacts = _import_artifacts_list(job_def, fpath, header.artifacts)
    images = _import_manifest_images(job_def['images'], fpath)
    img_base_name = _replace_variables(job_def['img-base-name'], fpath)
    return docker_manifest_job.DockerManifestJob(artifacts, images, img_base_name)

def _import_build_task(header: TaskHeader, steps_configs: List[Dict], fpath: str) -> task.BuildTask:
    jobs = []
    for job_def in steps_configs:
        _validate_dict(job_def, 'job', keyerrmsg=f"No 'job' key found in job description in 'steps' section of {fpath}")
        match job_def['job']:
            case 'yocto-build':
                jobs.append(_import_yocto_build_job(job_def, fpath, header))
            case 'docker-build':
                jobs.append(_import_docker_build_job(job_def, fpath, header))
            case 'file-transfer-from-container':
                jobs.append(_import_file_transfer_from_container_job(job_def, fpath, header))
            case 'docker-manifest':
                jobs.append(_import_docker_manifest_job(job_def, fpath, header))
            case _:
                raise ValueError(f"Unrecognized 'job' type: '{job_def['job']}' in {fpath}")

    return task.BuildTask(
        name=header.task_name,
        labels=header.labels,
        dependencies=header.dependencies,
        artifacts=header.artifacts,
        jobs=jobs,
        cli_args=header.cli_args
    )

def _import_yocto_flash_job(job_def: Dict, fpath: str, header: TaskHeader) -> flash_yocto_image_job.FlashYoctoImageJob:
    _validate_dict(job_def, 'yocto-image', keyerrmsg=f"Could not find 'yocto-image' section in 'yocto-flash' job in {fpath}")
    yocto_image_dep = job_def['yocto-image']
    yocto_image_dependency = _import_single_dependency(yocto_image_dep, fpath) if type(yocto_image_dep) == dict else _replace_variables(yocto_image_dep, fpath)
    return flash_yocto_image_job.FlashYoctoImageJob(image=yocto_image_dependency)

def _import_flash_task(header: TaskHeader, steps_configs: List[Dict], fpath: str) -> task.FlashTask:
    jobs = []
    for job_def in steps_configs:
        _validate_dict(job_def, 'job', keyerrmsg=f"No 'job' key found in job description in 'steps' section of {fpath}")
        match job_def['job']:
            case 'flash-yocto-image':
                jobs.append(_import_yocto_flash_job(job_def, fpath, header))
            case _:
                raise ValueError(f"Unrecognized 'job' type: '{job_def['job']}' in {fpath}")

    return task.FlashTask(
        name=header.task_name,
        labels=header.labels,
        dependencies=header.dependencies,
        artifacts=header.artifacts,
        jobs=jobs,
        cli_args=header.cli_args
    )

def _import_sanity_test_job(job_def: Dict, fpath: str) -> single_container_sanity_suite_job.SingleContainerSanitySuiteJob:
    _validate_dict(job_def, 'steps', keyerrmsg=f"Missing 'steps' section in 'single-container-sanity-suite' definition in {fpath}")
    sanity_test_steps = []
    steps_def = job_def['steps']
    for sdef in steps_def:
        _validate_dict(sdef, 'test-name', keyerrmsg=f"Missing 'test-name' from 'steps' section in {fpath}")
        _validate_dict(sdef, 'docker-image-under-test', keyerrmsg=f"Missing 'docker-image-under-test' from 'steps' section in {fpath}")
        dut = _replace_variables(sdef['docker-image-under-test'], fpath) if type(sdef['docker-image-under-test']) != dict else _import_single_dependency(sdef['docker-image-under-test'], fpath)
        test_name = _replace_variables(sdef['test-name'], fpath, {"DUT": dut})
        cmd_to_run_in_dut = _replace_variables(sdef.get('cmd-to-run-in-dut', None), fpath, {"DUT": dut})
        test_step = single_container_sanity_suite_job.SanityTest(test_name, dut, cmd_to_run_in_dut)
        sanity_test_steps.append(test_step)
    return single_container_sanity_suite_job.SingleContainerSanitySuiteJob(sanity_test_steps)

def _import_pytest_test_job(job_def: Dict, fpath: str) -> single_container_pytest_suite_job.SingleContainerPytestSuiteJob:
    _validate_dict(job_def, 'steps', keyerrmsg=f"Missing 'steps' section in 'single-container-pytest-suite' definition in {fpath}")
    _validate_dict(job_def, 'docker-image-under-test', keyerrmsg=f"Missing 'docker-image-under-test' in {fpath}")

    dut = _replace_variables(job_def['docker-image-under-test'], fpath) if type(job_def['docker-image-under-test']) != dict else _import_single_dependency(job_def['docker-image-under-test'], fpath)
    if 'cmd-to-run-in-dut' in job_def:
        cmd_to_run_in_dut = _replace_variables(job_def['cmd-to-run-in-dut'], fpath, {'DUT': dut})
    else:
        cmd_to_run_in_dut = None

    pytest_test_steps = []
    steps_def = job_def['steps']
    for sdef in steps_def:
        _validate_dict(sdef, 'test-name', keyerrmsg=f"Missing 'test-name' from 'steps' section in {fpath}")
        test_name = _replace_variables(sdef['test-name'], fpath, {"DUT": dut})
        expected_outputs = _import_expected_outputs(sdef, fpath, {'DUT': dut})
        unexpected_outputs = _import_unexpected_outputs(sdef, fpath, {'DUT': dut})
        if not expected_outputs and not unexpected_outputs:
            raise ValueError(f"Test '{test_name}' in {fpath} must have at least one expected output or unexpected output")
        test_step = single_container_pytest_suite_job.PytestTest(test_name, expected_outputs=expected_outputs, unexpected_outputs=unexpected_outputs)
        pytest_test_steps.append(test_step)

    return single_container_pytest_suite_job.SingleContainerPytestSuiteJob(pytest_test_steps, dut, cmd_to_run_in_dut)

def _import_expected_outputs(config: Dict, fpath: str, key_value_pairs: Dict) -> List[test_job.ExpectedOutput]:
    if 'expected-outputs' not in config:
        return []
    expected_outputs_def = config['expected-outputs']
    expected_outputs = []
    for expected_output in expected_outputs_def:
        _validate_dict(expected_output, 'what', keyerrmsg=f"Missing 'what' key in 'expected-outputs' in {fpath}")
        _validate_dict(expected_output, 'where', keyerrmsg=f"Missing 'where' key in 'expected-outputs' in {fpath}")
        what = _replace_variables(expected_output['what'], fpath, key_value_pairs)
        where = _replace_variables(expected_output['where'], fpath, key_value_pairs)
        # Check if 'where' refers to CLI: either ${CLI} before replacement, or equals CLI image after replacement
        is_cli = (expected_output['where'].strip() == "${CLI}" or (isinstance(where, str) and 'CLI' in key_value_pairs and where == key_value_pairs['CLI']))
        e = test_job.ExpectedOutput(what, where, cli=is_cli)
        expected_outputs.append(e)
    return expected_outputs

def _import_unexpected_outputs(config: Dict, fpath: str, key_value_pairs: Dict) -> List[test_job.UnexpectedOutput]:
    if 'unexpected-outputs' not in config:
        return []
    unexpected_outputs_def = config['unexpected-outputs']
    unexpected_outputs = []
    for unexpected_output in unexpected_outputs_def:
        _validate_dict(unexpected_output, 'what', keyerrmsg=f"Missing 'what' key in 'unexpected-outputs' in {fpath}")
        # 'where' is optional for unexpected-outputs, defaults to CLI
        where = _replace_variables(unexpected_output.get('where', '${CLI}'), fpath, key_value_pairs)
        what = _replace_variables(unexpected_output['what'], fpath, key_value_pairs)
        # Check if 'where' refers to CLI: either ${CLI} before replacement, or equals CLI image after replacement
        where_raw = unexpected_output.get('where', '${CLI}').strip()
        is_cli = (where_raw == "${CLI}" or (isinstance(where, str) and 'CLI' in key_value_pairs and where == key_value_pairs['CLI']))
        e = test_job.UnexpectedOutput(what, where, cli=is_cli)
        unexpected_outputs.append(e)
    return unexpected_outputs

def _import_unit_test_job(job_def: Dict, fpath: str) -> single_container_cli_suite_job.CLITest:
    _validate_dict(job_def, 'steps', keyerrmsg=f"Missing 'steps' section in 'single-container-cli-suite' definition in {fpath}")
    _validate_dict(job_def, 'docker-image-under-test', keyerrmsg=f"Missing 'docker-image-under-test' in {fpath}")
    _validate_dict(job_def, 'cli-image', keyerrmsg=f"Missing 'cli-image' key in {fpath}")
    dut = _replace_variables(job_def['docker-image-under-test'], fpath) if type(job_def['docker-image-under-test']) != dict else _import_single_dependency(job_def['docker-image-under-test'], fpath)
    cli_image = _replace_variables(job_def['cli-image'], fpath, {'DUT': dut}) if type(job_def['cli-image']) != dict else _import_single_dependency(job_def['cli-image'], fpath)
    cmd_to_run_in_dut = _replace_variables(job_def.get('cmd-to-run-in-dut', None), fpath, {'DUT': dut})
    dut_port_mappings = {k: v for mapping in job_def.get('dut-port-mappings', []) for k, v in mapping.items()}
    cli_test_steps = []
    steps_def = job_def['steps']
    for sdef in steps_def:
        _validate_dict(sdef, 'test-name', keyerrmsg=f"Missing 'test-name' from 'steps' section in {fpath}")
        _validate_dict(sdef, 'cmd-to-run-in-cli', keyerrmsg=f"Missing 'cmd-to-run-in-cli' from 'steps' section in {fpath}")
        test_name = _replace_variables(sdef['test-name'], fpath, {"DUT": dut, "CLI": cli_image})
        cli_cmd = _replace_variables(sdef['cmd-to-run-in-cli'], fpath, {"DUT": dut})
        expected_outputs = _import_expected_outputs(sdef, fpath, {'DUT': dut, 'CLI': cli_image})
        unexpected_outputs = _import_unexpected_outputs(sdef, fpath, {'DUT': dut, 'CLI': cli_image})
        if not expected_outputs and not unexpected_outputs:
            raise ValueError(f"Test '{test_name}' in {fpath} must have at least one expected output or unexpected output")
        cli_test_steps.append(single_container_cli_suite_job.CLITest(test_name, cli_image, cli_cmd, expected_outputs=expected_outputs, unexpected_outputs=unexpected_outputs))
    return single_container_cli_suite_job.SingleContainerCLISuiteJob(cli_test_steps, dut, cmd_to_run_in_dut, dut_port_mappings)

def _import_docker_compose_variables(config: Dict, fpath: str, cli: str) -> List[Tuple[str, str]]:
    variable_def_list = config.get('compose-docker-image-variables', [])
    for vardef in variable_def_list:
        if len(vardef.keys()) != 1 or len(vardef.values()) != 1:
            raise ValueError(f"'compose-docker-image-variables' section is mis-configured in {fpath}. Should be a list of <value-to-replace-in-file>: <value or dependency definition>")

    variables = []
    for vardef in variable_def_list:
        varname, var = [item for item in vardef.items()][0]  # Already asserted there should be exactly one item pair
        if type(var) == dict:
            var = _import_single_dependency(var, fpath, {'CLI': cli})
        else:
            var = _replace_variables(var, fpath, {'CLI': cli})
        variables.append((varname, var))
    return variables

def _import_compose_network_name(compose_fname: str) -> str:
    """
    Determine the name of the Docker compose network based on the information in the compose file.
    """
    # Compose files belong to the component whose tests use them, alongside that
    # component's task definitions - the same rule as Helm charts. Artie Tool does not
    # own any of them.
    compose_dpath = os.path.join(workspace.current_repo_root(), ".artie", "compose-files")
    compose_fpath = os.path.join(compose_dpath, compose_fname)
    with open(compose_fpath, 'r') as f:
        compose_config = yaml.load(f, yaml.FullLoader)
    _validate_dict(compose_config, 'name', keyerrmsg=f"Missing 'name' in docker compose file {compose_fpath}")
    _validate_dict(compose_config, 'networks', keyerrmsg=f"Missing 'networks' section in docker compose file {compose_fpath}; need a network to attach to.")
    if len([k for k in compose_config['networks'].keys()]) != 1:
        raise KeyError(f"Can't understand the 'networks' section in compose file {compose_fpath}; need exactly one item in the 'networks' section")
    network_name = [k for k in compose_config['networks'].keys()][0]
    return f"{network_name}"

def _import_integration_test_job(job_def: Dict, fpath: str) -> docker_compose_test_suite_job.DockerComposeTestSuiteJob:
    _validate_dict(job_def, 'steps', keyerrmsg=f"Missing 'steps' section in 'docker-compose-test-suite' definition in {fpath}")
    _validate_dict(job_def, 'compose-fname', keyerrmsg=f"Missing 'compose-fname' in 'docker-compose-test-suite' definition in {fpath}")
    _validate_dict(job_def, 'cli-image', keyerrmsg=f"Missing 'cli-image' definition in 'docker-compose-test-suite' definition in {fpath}")
    compose_fname = job_def['compose-fname']
    cli_image = _replace_variables(job_def['cli-image'], fpath) if type(job_def['cli-image']) != dict else _import_single_dependency(job_def['cli-image'], fpath)
    compose_docker_image_variables = _import_docker_compose_variables(job_def, fpath, cli_image)
    network = _import_compose_network_name(compose_fname)
    cli_test_steps = []
    steps_def = job_def['steps']
    for sdef in steps_def:
        _validate_dict(sdef, 'test-name', keyerrmsg=f"Missing 'test-name' from 'steps' section in {fpath}")
        test_name = _replace_variables(sdef['test-name'], fpath, {"CLI": cli_image})

        # Check if this uses parallel-cmds or cmd-to-run-in-cli
        if 'parallel-cmds' in sdef and 'cmd-to-run-in-cli' in sdef:
            raise ValueError(f"Test '{test_name}' in {fpath} cannot have both 'cmd-to-run-in-cli' and 'parallel-cmds'")

        if 'parallel-cmds' in sdef:
            # Parse parallel commands
            parallel_cmds = []
            for pcmd_def in sdef['parallel-cmds']:
                _validate_dict(pcmd_def, 'cmd', keyerrmsg=f"Missing 'cmd' in 'parallel-cmds' for test '{test_name}' in {fpath}")
                _validate_dict(pcmd_def, 'expected-outputs', keyerrmsg=f"Missing 'expected-outputs' in 'parallel-cmds' for test '{test_name}' in {fpath}")

                pcmd = _replace_variables(pcmd_def['cmd'], fpath, {"CLI": cli_image})

                # Parse expected outputs for this parallel command
                pcmd_expected_outputs = []
                for eout in pcmd_def['expected-outputs']:
                    _validate_dict(eout, 'what', keyerrmsg=f"Missing 'what' in 'expected-outputs' for parallel command in test '{test_name}' in {fpath}")
                    what = _replace_variables(eout['what'], fpath, {'CLI': cli_image})
                    # For parallel commands, outputs are always checked in CLI logs
                    pcmd_expected_outputs.append(test_job.ExpectedOutput(what, cli_image, cli=True))

                # Parse unexpected outputs if present
                pcmd_unexpected_outputs = []
                if 'unexpected-outputs' in pcmd_def:
                    for uout in pcmd_def['unexpected-outputs']:
                        _validate_dict(uout, 'what', keyerrmsg=f"Missing 'what' in 'unexpected-outputs' for parallel command in test '{test_name}' in {fpath}")
                        what = _replace_variables(uout['what'], fpath, {'CLI': cli_image})
                        pcmd_unexpected_outputs.append(test_job.UnexpectedOutput(what, cli_image, cli=True))

                parallel_cmds.append(test_job.ParallelCommand(pcmd, pcmd_expected_outputs, pcmd_unexpected_outputs))

            # Parse optional setup-cmds and teardown-cmds
            setup_cmds = []
            if 'setup-cmds' in sdef:
                setup_cmds = [_replace_variables(cmd, fpath, {"CLI": cli_image}) for cmd in sdef['setup-cmds']]

            teardown_cmds = []
            if 'teardown-cmds' in sdef:
                teardown_cmds = [_replace_variables(cmd, fpath, {"CLI": cli_image}) for cmd in sdef['teardown-cmds']]

            cli_test_steps.append(single_container_cli_suite_job.CLITest(test_name, cli_image, parallel_cmds=parallel_cmds, network=network, setup_cmds=setup_cmds, teardown_cmds=teardown_cmds))
        else:
            # Traditional single command path
            _validate_dict(sdef, 'cmd-to-run-in-cli', keyerrmsg=f"Missing 'cmd-to-run-in-cli' from 'steps' section in {fpath}")
            _validate_dict(sdef, 'expected-outputs', keyerrmsg=f"Missing 'expected-outputs' section from 'steps' section in {fpath}")
            cli_cmd = _replace_variables(sdef['cmd-to-run-in-cli'], fpath, {"CLI": cli_image})
            expected_outputs = _import_expected_outputs(sdef, fpath, {'CLI': cli_image})
            unexpected_outputs = _import_unexpected_outputs(sdef, fpath, {'CLI': cli_image})

            # Parse optional setup-cmds and teardown-cmds
            setup_cmds = []
            if 'setup-cmds' in sdef:
                setup_cmds = [_replace_variables(cmd, fpath, {"CLI": cli_image}) for cmd in sdef['setup-cmds']]

            teardown_cmds = []
            if 'teardown-cmds' in sdef:
                teardown_cmds = [_replace_variables(cmd, fpath, {"CLI": cli_image}) for cmd in sdef['teardown-cmds']]

            cli_test_steps.append(single_container_cli_suite_job.CLITest(test_name, cli_image, cli_cmd, expected_outputs, network=network, setup_cmds=setup_cmds, teardown_cmds=teardown_cmds, unexpected_outputs=unexpected_outputs))
    return docker_compose_test_suite_job.DockerComposeTestSuiteJob(cli_test_steps, compose_fname, compose_docker_image_variables, network)

def _import_hardware_test_job(job_def: Dict, fpath: str) -> hardware_test_job.HardwareTestJob:
    _validate_dict(job_def, 'steps', keyerrmsg=f"Missing 'steps' section in 'hardware-test-suite' definition in {fpath}")
    cli_test_steps = []
    steps_def = job_def['steps']
    for sdef in steps_def:
        _validate_dict(sdef, 'test-name', keyerrmsg=f"Missing 'test-name' from 'steps' section in {fpath}")
        _validate_dict(sdef, 'cmds-to-run-in-cli', keyerrmsg=f"Missing 'cmds-to-run-in-cli' from 'steps' section in {fpath}")
        _validate_dict(sdef, 'expected-results', keyerrmsg=f"Missing 'expected-outputs' section from 'steps' section in {fpath}")
        test_name = _replace_variables(sdef['test-name'], fpath)
        cli_cmds = [_replace_variables(cmd, fpath) for cmd in sdef['cmds-to-run-in-cli']]
        expected_results = sdef['expected-results']
        cli_test_steps.append(hardware_test_job.HWTest(test_name, cli_cmds, expected_results))
    return hardware_test_job.HardwareTestJob(cli_test_steps)

def _import_test_task(header: TaskHeader, steps_configs: List[Dict], fpath: str) -> task.TestTask:
    test_task_type = task.TestTask
    jobs = []
    for job_def in steps_configs:
        _validate_dict(job_def, 'job', keyerrmsg=f"No 'job' key found in job description in 'steps' section of {fpath}")
        match job_def['job']:
            case 'single-container-sanity-suite':
                jobs.append(_import_sanity_test_job(job_def, fpath))
            case 'single-container-pytest-suite':
                jobs.append(_import_pytest_test_job(job_def, fpath))
            case 'single-container-cli-suite':
                jobs.append(_import_unit_test_job(job_def, fpath))
            case 'docker-compose-test-suite':
                jobs.append(_import_integration_test_job(job_def, fpath))
            case 'hardware-test-suite':
                test_task_type = task.HardwareTestTask
                jobs.append(_import_hardware_test_job(job_def, fpath))
            case _:
                raise ValueError(f"Unrecognized 'job' type: '{job_def['job']}' in {fpath}")

    return test_task_type(
        name=header.task_name,
        labels=header.labels,
        dependencies=header.dependencies,
        artifacts=header.artifacts,
        jobs=jobs,
        cli_args=header.cli_args
    )

def _convert_deploy_what(what_val: str) -> deploy_job.DeploymentConfigurations:
    """
    Raises an exception if the given `what_val` is invalid for a deployment job,
    otherwise returns the converted value.
    """
    match what_val:
        case deploy_job.DeploymentConfigurations.BASE:
            return deploy_job.DeploymentConfigurations.BASE
        case deploy_job.DeploymentConfigurations.ARTIE_REFERENCE_STACK:
            return deploy_job.DeploymentConfigurations.ARTIE_REFERENCE_STACK
        case deploy_job.DeploymentConfigurations.TELEOP:
            return deploy_job.DeploymentConfigurations.TELEOP
        case deploy_job.DeploymentConfigurations.DEMO_STACK:
            return deploy_job.DeploymentConfigurations.DEMO_STACK
        case deploy_job.DeploymentConfigurations.CUSTOM:
            return deploy_job.DeploymentConfigurations.CUSTOM
        case _:
            raise ValueError(f"Invalid value for 'what' in deployment job: {what_val}")

def _import_add_deploy_job(job_def: Dict, fpath: str, header: TaskHeader) -> deploy_job.AddDeployJob:
    _validate_dict(job_def, 'what', keyerrmsg=f"Missing 'what' definition in 'job' definition in {fpath}")
    what = _convert_deploy_what(job_def['what'])
    # Chart paths are relative to the component that owns the deploy task, so a component
    # ships the chart that deploys it rather than leaving it in Artie Tool.
    chart = os.path.join(workspace.current_repo_root(), job_def['chart'])
    return deploy_job.AddDeployJob(header.artifacts, what, chart)

def _import_deploy_task(header: TaskHeader, steps_configs: List[Dict], fpath: str) -> task.DeployTask:
    jobs = []
    for job_def in steps_configs:
        _validate_dict(job_def, 'job', keyerrmsg=f"No 'job' key found in job description in 'steps' section of {fpath}")
        match job_def['job']:
            case 'add':
                jobs.append(_import_add_deploy_job(job_def, fpath, header))
            case _:
                raise ValueError(f"Unrecognized 'job' type: '{job_def['job']}' in {fpath}")

    return task.DeployTask(
        name=header.task_name,
        labels=header.labels,
        dependencies=header.dependencies,
        artifacts=header.artifacts,
        jobs=jobs,
        cli_args=header.cli_args
    )

def _import_task(fpath: str) -> task.Task:
    """
    Import a `Task` subclass from the given `fpath` configuration file.
    """
    try:
        with open(fpath, 'r') as f:
            task_config = yaml.load(f, yaml.FullLoader)

        if task_config is None:
            # An empty YAML file is a placeholder for a task that hasn't been written yet.
            # Skip it rather than taking down every other task with it.
            print(f"Skipping {fpath}: file is empty.", file=sys.stderr)
            return None

        _validate_dict(task_config, 'type')
        _validate_dict(task_config, 'steps')
        task_type = task_config['type']
        task_header = _import_task_header(task_config, fpath)
        match task_type:
            case TaskTypes.BUILD:
                return _import_build_task(task_header, task_config['steps'], fpath)
            case TaskTypes.TEST:
                return _import_test_task(task_header, task_config['steps'], fpath)
            case TaskTypes.FLASH:
                return _import_flash_task(task_header, task_config['steps'], fpath)
            case TaskTypes.RELEASE:
                raise NotImplementedError("Have not implemented release tasks yet")
            case TaskTypes.DEPLOY:
                return _import_deploy_task(task_header, task_config['steps'], fpath)
            case _:
                raise ValueError(f"Unrecognized 'type' value in {fpath}: {task_type}")
    except Exception as e:
        # stderr, so that a command producing --json or --yaml on stdout stays parseable.
        print(f"Cannot import {fpath}: {e}", file=sys.stderr)
        raise e

# Set to 1 to make a task definition that fails to load an error rather than a warning.
# CI sets it: there, a broken task file is exactly what should fail the build.
STRICT_TASKS_ENV_VAR = "ARTIE_STRICT_TASKS"

def _strict_task_loading() -> bool:
    return os.environ.get(STRICT_TASKS_ENV_VAR, "").strip().lower() in ("1", "true", "yes", "on")

def import_tasks(dpath: str, repo: str = None, strict: bool = None) -> List[task.Task]:
    """
    Import all tasks that we find in the given directory, recursively
    and return them as a list of `Task` subclasses.

    `repo`, if given, names the component that owns these definitions. It is recorded on
    each Task and makes ${REPO_ROOT} inside them resolve to that component's checkout.

    A definition that cannot be loaded is skipped with a warning, unless `strict` (by
    default, the ARTIE_STRICT_TASKS environment variable) says to raise. Skipping is the
    right default for a user: Artie Tool from a package index and a workspace synced at
    some other time do not always agree, and one task that no longer loads should not
    take every other command - `--help` included - down with it.
    """
    if strict is None:
        strict = _strict_task_loading()

    fpaths = glob.glob(os.path.join(dpath, "**", "*.yaml"), recursive=True)
    task_to_yaml_dict = {}
    tasks = []
    skipped = 0
    with workspace.importing_repo(repo):
        for fpath in fpaths:
            try:
                t = _import_task(fpath)
            except Exception:
                if strict:
                    raise
                skipped += 1
                continue

            if t is None:
                continue
            elif t.name in task_to_yaml_dict:
                raise FileExistsError(f"Already have a task with the name {t.name}. Task names must be unique. Offending YAML files: {fpath} and {task_to_yaml_dict[t.name]}")
            else:
                t.repo = repo
                task_to_yaml_dict[t.name] = fpath
                tasks.append(t)

    if skipped:
        where = f"'{repo}'" if repo else dpath
        print(
            f"Warning: skipped {skipped} task definition(s) in {where} that could not be loaded (see above). "
            f"If that checkout is out of date, 'artie-tool workspace sync' may fix it. "
            f"Set {STRICT_TASKS_ENV_VAR}=1 to make this an error.",
            file=sys.stderr,
        )
    return tasks

# The kinds of task Artie Tool understands. Each maps to a '<kind>-tasks' directory.
TASK_KINDS = ("build", "test", "deploy", "flash")

# Where a component keeps the definitions of the tasks that build, test and deploy it.
TASK_SUBDIR = os.path.join(".artie", "tasks")

def task_directory(repo: str, kind: str) -> str:
    """
    Return the directory holding `repo`'s definitions of the given kind of task.
    """
    return os.path.join(workspace.repo_path(repo), TASK_SUBDIR, f"{kind}-tasks")

def discover_tasks(kind: str) -> List[task.Task]:
    """
    Import every task of the given kind from every component in the workspace.

    Each component owns the definitions of the tasks that build, test and deploy it, in
    its own '.artie/tasks/<kind>-tasks' directory, so Artie Tool does not need to know
    what any particular component contains - only where its checkout is.

    Task names are the subcommands a user types, so they have to stay unique across the
    whole workspace; two components claiming the same name is an error that names both.
    """
    if kind not in TASK_KINDS:
        raise ValueError(f"Unknown task kind '{kind}'. Expected one of: {', '.join(TASK_KINDS)}")

    tasks = []
    owner_of = {}
    for repo in workspace.known_repo_names():
        dpath = task_directory(repo, kind)
        if not os.path.isdir(dpath):
            continue

        for t in import_tasks(dpath, repo=repo):
            if t.name in owner_of:
                raise FileExistsError(
                    f"Both '{owner_of[t.name]}' and '{repo}' define a {kind} task named '{t.name}'. "
                    f"Task names are the subcommands users type, so they must be unique across all components."
                )
            owner_of[t.name] = repo
            tasks.append(t)

    return tasks
