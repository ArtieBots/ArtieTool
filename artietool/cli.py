"""
Artie Tool is the build system, test harness, and release pipeline
for all the Artie software components.

Choose from one of the commands and try --help,
as in `artie-tool test --help`
"""
from . import common
from . import docker
from .build import build
from .deploy import deploy
from .flash import flash
from .get import get
from .infrastructure import artifact
from .install import install
from .install import uninstall
from .release import release
from .status import status
from .test import test
from . import workspace
from . import workspacecmd
import argparse
import multiprocessing
import os
import signal

def handle_sigint(sig, stack_frame):
    """
    Handle shutting down all the remaining Docker containers, if any.
    """
    docker.clean_docker_containers()
    common.clean_build_stuff()
    exit(130)

def _clean(args):
    """
    Clean up after anything artie-tool may have done.
    """
    artifact.initialize(args)

    if args.all:
        common.clean()
    else:
        common.clean_build_stuff()

    # Now call 'clean()' on all possible tasks
    all_tasks = []
    all_tasks.extend(build.build_tasks())
    all_tasks.extend(test.test_tasks())
    all_tasks.extend(flash.flash_tasks())
    for t in all_tasks:
        t.clean(args)

def _help(args):
    """
    Print the help message.
    """
    args.parser.print_help()

def build_parser() -> argparse.ArgumentParser:
    """
    Construct the top-level Artie Tool argument parser.
    """
    # Set up parser
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    subparsers = parser.add_subparsers(title="Command", description="Artie Tool Command", help="The top-level command to invoke with Artie Tool")

    # Global arguments useful for at least two commands
    ## Have to create a second argparser that does NOT have all the subparsers. This one just has options.
    ## All [parents] should be derived from this one, while all subparsers get derived down the other chain.
    ## It's gross, but seems to be how argparse works with subcommands and global options.
    option_parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    group = option_parser.add_argument_group("Global", "Global Options")
    group.add_argument("-l", "--loglevel", type=str, default="info", choices=["debug", "info", "warning", "error"], help="The log level. Default: %(default)s")
    group.add_argument("-e", "--enable-error-tracing", action='store_true', help="If given, error messages will include stack traces when possible.")
    group.add_argument("-o", "--output", type=str, default=None, help="If given, should be a path to a file we will create and log to.")
    group.add_argument("--artie-name", default=None, type=str, help="[Deployment, HW testing, Status, and Install] If not given, we automatically detect an Artie on the cluster. If you have more than one Artie, you should give the name of the Artie you want to interact with.")
    group.add_argument("--artifact-folder", default=common.default_build_location(), help="Where to store the output artifacts. Default: %(default)s")
    group.add_argument("--fail-fast", action='store_true', help="If given, we will stop the procedure on the first failure (including test case failures).")
    group.add_argument("--force-build", action='store_true', help="If given, build tasks will run even if they already have their artifacts built.")
    group.add_argument("--docker-logs", action='store_true', help="If given, we print Docker logs as we receive them (normally they are hidden).")
    group.add_argument("--docker-no-cache", action='store_true', help="If given, we pass --no-cache to Docker builds.")
    group.add_argument("--docker-repo", default=None, type=str, help="Docker repository for pushing/pulling.")
    group.add_argument("--docker-tag", default=None, type=str, help="Stamp every image built in this run with this tag. If not given, each image is tagged with the version of the component it is built from (see the VERSION file in each component).")
    group.add_argument("--docker-password", default=None, type=str, help="The password to use for docker login. For CI, please use the environment variable ARTIE_TOOL_DOCKER_PASSWORD. If both are given, we use this arg instead of the env variable.")
    group.add_argument("--docker-username", default=None, type=str, help="The username for docker login. If not given, we do not attempt to login before pushing images.")
    group.add_argument("--insecure-docker-repo", action='store_true', help="(Experimental) If you are pushing a multiarch image to an insecure repo, you will need this flag.")
    group.add_argument("--kube-config", default=None, type=common.argparse_file_path_type, help="Path to a Kube Config file if you do not store yours in the default location. If you do not know what this is, you can safely ignore it.")
    group.add_argument("--kube-timeout-s", default=180, type=int, help="Timeout (s) for commands that deal with the K8S cluster. Default: %(default)s")
    group.add_argument("--nprocs", default=multiprocessing.cpu_count(), type=int, help="If given, we will use at most this many processes to parallelize the command. Default: %(default)s")
    group.add_argument("--workspace", default=None, type=str, help=f"Directory that Artie's repositories are cloned into. Overrides ARTIE_WORKSPACE and the config file. Default: {workspace.DEFAULT_WORKSPACE}")
    group.add_argument("--repo", action='append', default=None, metavar="NAME=PATH", help=f"Use an existing checkout for one component instead of cloning it, as in --repo ardk=~/repos/ArDK. May be given more than once. Known components: {', '.join(workspace.known_repo_names())}")
    group.add_argument("--channel", default=None, type=str, help="Release channel to resolve prebuilt artifacts from. Overrides ARTIE_CHANNEL and the config file.")
    group.add_argument("--component", action='append', default=None, metavar="NAME", help=f"Only run tasks belonging to this component. May be given more than once. Other components' tasks stay loaded so that dependencies still resolve, and their images are pulled rather than rebuilt - which is how each repository's CI builds only itself. Known components: {', '.join(workspace.known_repo_names())}")
    group.add_argument("--release-file", default=None, type=str, help="Path to a release manifest. Pins every component to the version that manifest names, so a build or deployment reproduces exactly that combination. Generate one with 'artie-tool release manifest'.")

    # Parser for build command
    parser_build = subparsers.add_parser("build", parents=[option_parser])
    build.fill_subparser(parser_build, option_parser)

    # Parser for release command
    parser_release = subparsers.add_parser("release", parents=[option_parser])
    release.fill_subparser(parser_release, option_parser)

    # Parser for test command
    parser_test = subparsers.add_parser("test", parents=[option_parser])
    test.fill_subparser(parser_test, option_parser)

    # Parser for the flash command
    parser_flash = subparsers.add_parser("flash", parents=[option_parser])
    flash.fill_subparser(parser_flash, option_parser)

    # Parser for the install command
    parser_install = subparsers.add_parser("install", parents=[option_parser])
    install.fill_subparser(parser_install, option_parser)

    # Parser for the uninstall command
    parser_uninstall = subparsers.add_parser("uninstall", parents=[option_parser])
    uninstall.fill_subparser(parser_uninstall, option_parser)

    # Parser for the deploy command
    parser_deploy = subparsers.add_parser("deploy", parents=[option_parser])
    deploy.fill_subparser(parser_deploy, option_parser)

    # Parser for the status command
    parser_status = subparsers.add_parser("status", parents=[option_parser])
    status.fill_subparser(parser_status, option_parser)

    # Parser for the get command
    parser_get = subparsers.add_parser("get", parents=[option_parser])
    get.fill_subparser(parser_get, option_parser)

    # Parser for the workspace command
    parser_workspace = subparsers.add_parser("workspace", parents=[option_parser])
    workspacecmd.fill_subparser(parser_workspace, option_parser)

    # Parser for clean command
    parser_clean = subparsers.add_parser("clean", parents=[option_parser])
    parser_clean.add_argument("--all", action='store_true', help="If given, we will also remove everything in build-artifacts/")
    parser_clean.set_defaults(cmd=_clean)

    # Parser for the help command
    parser_help = subparsers.add_parser("help", parents=[option_parser])
    parser_help.set_defaults(cmd=_help, parser=parser)

    return parser

def _preparse_workspace_args(argv=None) -> argparse.Namespace:
    """
    Pick the options that say where each component's checkout lives out of `argv`,
    ignoring everything else.

    Building the parser discovers every component's tasks - each task is a subcommand -
    and discovery reads them from wherever the workspace configuration says each
    checkout is. So the configuration has to know about --repo, --workspace and
    --channel before the parser exists, or a run like CI's
    `artie-tool build all --repo ardk=$(pwd) --component ardk` finds none of ArDK's
    tasks.
    """
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--workspace", default=None, type=str)
    pre.add_argument("--repo", action='append', default=None)
    pre.add_argument("--channel", default=None, type=str)
    known, _ = pre.parse_known_args(argv)
    return known

def main():
    """
    Entry point for the `artie-tool` console script.
    """
    # Must come before build_parser(), which discovers tasks - see the docstring.
    workspace.config(_preparse_workspace_args())

    parser = build_parser()

    # Parse the args
    args = parser.parse_args()
    if not hasattr(args, 'kube_config') or args.kube_config is None:
        args.kube_config = os.path.join(os.path.expanduser('~'), ".kube", "config.artie")

    # Set up logging
    common.set_up_logging(args)

    # Resolve the workspace configuration once, folding in any command line overrides, so
    # that everything downstream - including ${REPO:<name>} substitution in task
    # definitions - sees the same view of where each component's source lives.
    # Resolve the workspace configuration and any release manifest. Task processes do
    # the same for themselves, since they cannot inherit it.
    workspace.initialize(args)

    # Try to close gracefully with CTRL-C
    signal.signal(signal.SIGINT, handle_sigint)

    # Run the chosen command
    if not hasattr(args, "cmd"):
        parser.print_usage()
    else:
        retcode = args.cmd(args)

        if not retcode:
            # Note! CI depends on this log string to determine if all tests passed.
            common.info("All tasks succeeded")
        else:
            common.error("At least one task did not succeed")

        # No more logging after this: flush the logger
        common.shutdown_logging()

        if retcode is not None:
            exit(retcode)

if __name__ == "__main__":
    main()
