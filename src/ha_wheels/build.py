import argparse
import json
import os
import shutil
import sys
import tempfile
from operator import itemgetter
from pathlib import Path
from typing import TypedDict

from expandvars import expand
from packaging.utils import parse_wheel_filename

from .patch_package import (
    PATCHES_JSON_PATH,
    patch_package,
    resolve_patch_config,
)
from .utils import (
    DOCKER_PLATFORM_TO_WHEEL_ARCH,
    compiled_requirements_pattern,
    get_build_backend,
    get_target_platform,
    pip_compile,
    pip_download_unpack,
    run_cmd,
)


class BuildGroup(TypedDict):
    requirements: list[str]
    build_env: dict[str, str]
    skip_auditwheel: bool


class BuildContext(TypedDict):
    builds: list[BuildGroup]


def build(
    wheel_dir: Path | str,
    requirements_file: str | None = None,
    requirement_specifiers: str | None = None,
) -> None:
    if not requirements_file and not requirement_specifiers:
        raise ValueError(
            "Specify at least one requirements file or requirement specifier."
        )

    wheel_dir = Path(wheel_dir)
    wheel_dir.mkdir(parents=True, exist_ok=True)

    context = get_build_context(
        requirements_file,
        requirement_specifiers,
    )

    for requirements, build_env, skip_auditwheel in map(
        itemgetter("requirements", "build_env", "skip_auditwheel"),
        context["builds"],
    ):
        with tempfile.TemporaryDirectory() as tmp_dir:
            raw_wheel_dir_path = Path(tmp_dir) / "raw_wheel_dir"

            requirements_path = Path(tmp_dir) / "requirements.txt"
            requirements_path.write_text("\n".join(requirements), encoding="utf-8")
            requirements_arg = ["-r", str(requirements_path)]

            run_cmd(
                sys.executable,
                "-m",
                "pip",
                "wheel",
                *requirements_arg,
                "--no-deps",
                "--no-binary",
                ":all:",
                "--wheel-dir",
                str(raw_wheel_dir_path),
                env=build_env,
                print_output=True,
            )

            wheels = list(raw_wheel_dir_path.glob("*.whl"))
            if not wheels:
                raise RuntimeError("Failed to generate any .whl files.")

            target_platform = get_target_platform(env=build_env)
            target_wheel_arch = DOCKER_PLATFORM_TO_WHEEL_ARCH.get(target_platform)
            skip_auditwheel = skip_auditwheel or (
                # non-linux
                target_platform == "unknown"
            )

            for wheel in wheels:
                name, version, _, tags = parse_wheel_filename(wheel.name)

                if len(tags) == 1 and next(iter(tags)).platform == "any":
                    raise ValueError(
                        f"{name}=={version} was built as a pure-Python package."
                    )
                elif not skip_auditwheel and (
                    not target_wheel_arch
                    or not any(tag.platform.endswith(target_wheel_arch) for tag in tags)
                ):
                    platforms = ", ".join(tag.platform for tag in tags)
                    raise ValueError(
                        f"{name}=={version} architecture mismatch: expected "
                        f"({target_wheel_arch}), but wheel supports '{platforms}'."
                    )
                elif (
                    skip_auditwheel
                    and (
                        wheel_platform_prefix := build_env.get("WHEEL_PLATFORM_PREFIX")
                    )
                    and not any(wheel_platform_prefix in tag.platform for tag in tags)
                ):
                    platforms = ", ".join(sorted({tag.platform for tag in tags}))
                    raise ValueError(
                        f"Cannot skip auditwheel for '{wheel.name}': expected a '{wheel_platform_prefix}' "
                        f"platform tag, but found '{platforms}'."
                    )

                if skip_auditwheel:
                    shutil.copy2(wheel, wheel_dir)
                else:
                    run_cmd(
                        "auditwheel",
                        "repair",
                        "--arch",
                        target_wheel_arch or "",
                        str(wheel),
                        "--wheel-dir",
                        str(wheel_dir),
                        print_output=True,
                    )


def get_build_context(
    requirements_file: str | None = None,
    requirement_specifiers: str | None = None,
) -> BuildContext:

    cpu = os.cpu_count() or 4
    build_env_common = os.environ.copy()
    build_env_common["MAKEFLAGS"] = f"-j{cpu}"

    platform = get_target_platform()

    packages: list[tuple[str, str]] = compiled_requirements_pattern.findall(
        # ensure pip compile
        pip_compile(requirements_file, requirement_specifiers, no_deps=True)
    )
    patches = json.loads(PATCHES_JSON_PATH.read_text(encoding="utf-8"))

    bulk_group: BuildGroup = {
        "requirements": [],
        "build_env": build_env_common,
        "skip_auditwheel": False,
    }
    context: BuildContext = {"builds": []}

    for name, version in packages:
        build_env = build_env_common
        requirement_specifier = f"{name}=={version}"
        package_config = patches.get(requirement_specifier) or patches.get(name)

        resolved_config = (
            resolve_patch_config(package_config, platform) if package_config else {}
        )
        env = resolved_config.get("env")
        patch_files = resolved_config.get("patch_files", [])
        modified_specifiers = resolved_config.get("requirement_specifiers")
        run = resolved_config.get("run")

        if env:
            build_env = build_env.copy()
            for item in env:
                key, value = item.split("=", 1)
                build_env[key] = expand(value, environ=build_env)

        requirement = requirement_specifier
        if patch_files:
            patched_source_dir = patch_package(requirement_specifier, patch_files)
            requirement = f"{name} @ file://{patched_source_dir}"
        elif modified_specifiers:
            requirement = modified_specifiers.format(version=version)

        env_run = build_env.get("HA_WHEELS_PREBUILD_CMD")
        build_backend = None

        if run or env_run:
            with tempfile.TemporaryDirectory(delete=False) as tmp_dir:
                source_dir = pip_download_unpack(requirement, tmp_dir)

                for cmd in (env_run, run):
                    if not cmd:
                        continue

                    run_cmd(
                        cmd,
                        shell=True,
                        cwd=source_dir,
                        env=build_env,
                        print_output=True,
                    )

                requirement = f"{name} @ file://{source_dir}"
                build_backend = get_build_backend(source_dir, normalized=True)

        skip_auditwheel = build_env.get("HA_WHEELS_SKIP_AUDITWHEEL") == "1" or (
            build_env.get(f"HA_WHEELS_SKIP_AUDITWHEEL_{build_backend}") == "1"
            if build_backend
            else False
        )

        is_in_bulk = not (env or run or env_run)
        group: BuildGroup = (
            bulk_group
            if is_in_bulk
            else {
                "requirements": [],
                "build_env": build_env,
                "skip_auditwheel": skip_auditwheel,
            }
        )
        group["requirements"] = [*group["requirements"], requirement]
        group["build_env"] = build_env
        group["skip_auditwheel"] = skip_auditwheel
        if not is_in_bulk:
            context["builds"].append(group)

    if bulk_group.get("requirements"):
        context["builds"].insert(0, bulk_group)

    return context


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    parser.add_argument(
        "-w",
        "--wheel-dir",
        type=str,
        required=True,
        help="Wheel dir",
    )

    parser.add_argument(
        "requirement_specifiers",
        type=str,
        nargs="?",
        help="Requirement specifiers",
    )

    parser.add_argument(
        "-r",
        "--requirement",
        type=str,
        required=False,
        help="Requirements file",
    )

    args = parser.parse_args()

    build(
        wheel_dir=args.wheel_dir,
        requirements_file=args.requirement,
        requirement_specifiers=args.requirement_specifiers,
    )


if __name__ == "__main__":
    main()
