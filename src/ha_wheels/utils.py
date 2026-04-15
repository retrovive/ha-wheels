import os
import platform
import re
import subprocess
import sys
import tempfile
import tomllib
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from packaging.requirements import Requirement
from unearth import PackageFinder

if TYPE_CHECKING:
    from aiohttp import ClientSession

ROOT_DIR = next(
    p for p in Path(__file__).resolve().parents if (p / "pyproject.toml").exists()
)
PATCHES_DIR = ROOT_DIR / "patches"

# pkg==version
compiled_requirements_pattern = re.compile(r"([^=\n]+)==([^\n]+)")
# pkg-version-py3-none-any.whl
wheels_pattern = re.compile(r"(?m)(?=^([^- \n]+)-([^- \n]+))(^.*)$")
# <a href="https://example.com/packages/pkg-version-py3-none-any.whl">
# <a href="pkg-version-py3-none-any.whl">
# <a href="/pkg-index/pkg-version-py3-none-any.whl">
ahref_wheels_pattern = re.compile(r"<a\b[^>]*href=[\"'][^\"']*?([^/'\"]+\.whl)[\"']")


def run_cmd(
    *args: str,
    timeout: float | None = None,
    check: bool = True,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    shell: bool = False,
    print_output: bool = False,
) -> subprocess.CompletedProcess:
    output = []

    with subprocess.Popen(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=cwd,
        env=env,
        shell=shell,
        text=True,
        bufsize=1,
    ) as process:
        assert process.stdout is not None

        for line in process.stdout:
            output.append(line)
            if print_output:
                sys.stdout.write(line)
                sys.stdout.flush()

        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as error:
            process.kill()
            process.wait()
            error.output = "".join(output)
            raise

    completed_process = subprocess.CompletedProcess(
        args=args,
        returncode=process.returncode,
        stdout="".join(output),
    )

    if check and completed_process.returncode:
        completed_process.check_returncode()

    return completed_process


def pip_compile(
    requirements_file: list[str] | str | None = None,
    requirement_specifiers: str | None = None,
    no_deps: bool = False,
) -> str:
    if not requirements_file:
        requirements_list = []
    else:
        requirements_list = (
            requirements_file
            if isinstance(requirements_file, list)
            else [requirements_file]
        )

    with tempfile.TemporaryDirectory() as tmp_dir:
        output_path = Path(tmp_dir) / f"{uuid.uuid4().hex}_compiled_requirements.txt"

        if requirement_specifiers:
            requirement_from_specifiers_path = (
                Path(tmp_dir) / f"{uuid.uuid4().hex}_requirements_from_specifiers.txt"
            )
            requirement_from_specifiers_path.write_text(
                "\n".join(requirement_specifiers.split()), encoding="utf-8"
            )
            requirements_list.append(str(requirement_from_specifiers_path))

        run_cmd(
            "uv",
            "pip",
            "compile",
            *(requirements_list),
            "--no-header",
            "--no-annotate",
            *(["--no-deps"] if no_deps else []),
            "-o",
            str(output_path),
        )

        compiled_requirements = output_path.read_text(encoding="utf-8")

    return compiled_requirements


def pip_download_unpack(requirement: Requirement | str, source_dir: Path | str) -> Path:
    finder = PackageFinder(no_binary=[":all:"])
    result = finder.find_best_match(requirement)

    if not result.best:
        raise LookupError(f"No source distribution was found for {requirement!s}")

    return finder.download_and_unpack(result.best.link, source_dir)


def get_build_backend(project_dir: str | Path = ".", normalized: bool = False) -> str:
    pyproject = Path(project_dir) / "pyproject.toml"
    if not pyproject.is_file():
        return "setuptools.build_meta:__legacy__"

    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    build_system = data.get("build-system")

    if not build_system:
        return "setuptools.build_meta:__legacy__"

    build_backend = build_system.get("build-backend", "setuptools.build_meta")

    if normalized:
        normalized_backend = re.sub(r"[^a-zA-Z0-9]", "_", build_backend).upper()
        return normalized_backend

    return build_backend


def get_target_platform(env=os.environ) -> str:
    target_platform = env.get("TARGETPLATFORM")
    if target_platform:
        return target_platform

    os_name = platform.system().lower()
    if os_name != "linux":
        return "unknown"

    machine = platform.machine().lower()

    if machine in ("x86_64", "amd64"):
        arch = "amd64"
    elif machine in ("aarch64", "arm64"):
        arch = "arm64"
    elif "v7" in machine:
        arch = "arm/v7"
    elif "v6" in machine:
        arch = "arm/v6"
    elif machine in ("i386", "i686", "x86"):
        arch = "386"
    else:
        arch = machine

    return f"linux/{arch}"


DOCKER_PLATFORM_TO_WHEEL_ARCH = {
    "linux/amd64": "x86_64",
    "linux/arm64": "aarch64",
    "linux/arm64/v8": "aarch64",
    "linux/arm/v7": "armv7l",
    "linux/arm/v6": "armv6l",
    "linux/386": "i686",
}


async def fetch_text(session: ClientSession, url: str) -> str:
    async with session.get(url) as response:
        response.raise_for_status()
        return await response.text()
