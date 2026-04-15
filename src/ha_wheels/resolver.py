import argparse
import asyncio
import tempfile
from collections import defaultdict
from pathlib import Path

import aiohttp
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

from .const import (
    CORE_BASE_URL_TEMPLATE,
    IGNORED_PACKAGES,
    REQUIREMENT_FILES,
    REQUIREMENTS_FILE_MAIN,
)
from .utils import (
    ahref_wheels_pattern,
    compiled_requirements_pattern,
    fetch_text,
    pip_compile,
    wheels_pattern,
)


async def resolve_build_packages(
    ha_version: str, reference_wheels_url: str, cached_wheels_url: str | None = None
) -> list[str]:
    # fmt: off
    requirement_files_dict, reference_wheels, cached_wheels = await asyncio.gather(
        fetch_requirements(ha_version),
        get_wheels(reference_wheels_url),
        get_wheels(cached_wheels_url) if cached_wheels_url else asyncio.sleep(0, result=[]) 
    )
    # fmt: on

    with tempfile.TemporaryDirectory() as tmp_dir:
        requirements_file_path: Path | None = None

        for name, content in requirement_files_dict.items():
            path = Path(tmp_dir) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

            if name == REQUIREMENTS_FILE_MAIN:
                requirements_file_path = path

        if requirements_file_path is None:
            raise RuntimeError(
                f"Home Assistant {ha_version} requirements response did not include "
                f"the main requirements file ({REQUIREMENTS_FILE_MAIN})."
            )
        compiled_requirements = pip_compile(str(requirements_file_path))

    return get_build_packages(compiled_requirements, reference_wheels, cached_wheels)


def get_build_packages(
    compiled_requirements: str,
    reference_wheels: list[str],
    cached_wheels: list[str] | None = None,
) -> list[str]:
    reference_wheels_parsed: list[tuple[str, str, str]] = wheels_pattern.findall(
        "\n".join(reference_wheels)
    )

    cached_wheels_parsed: list[tuple[str, str, str]] = (
        wheels_pattern.findall("\n".join(cached_wheels)) if cached_wheels else []
    )

    packages: list[tuple[str, str]] = compiled_requirements_pattern.findall(
        compiled_requirements
    )

    reference_wheel_dict_normalized = defaultdict(list)
    cached_wheel_dict_normalized = defaultdict(list)

    for wheels_list, normalized_wheels_dict in (
        (reference_wheels_parsed, reference_wheel_dict_normalized),
        (cached_wheels_parsed, cached_wheel_dict_normalized),
    ):
        for name, version, w_str in wheels_list:
            normalized_name = canonicalize_name(name)
            w_key = (normalized_name.replace("-", "_"), version)

            normalized_wheels_dict[w_key].append(w_str)

    supported_tags = set(sys_tags())

    build_packages = []
    for name, version in packages:
        if name in IGNORED_PACKAGES:
            continue

        normalized_name = canonicalize_name(name)
        w_key = (normalized_name.replace("-", "_"), version)

        is_cached = False
        cached_pkg_wheels = cached_wheel_dict_normalized.get(w_key)
        if cached_pkg_wheels:
            for wheel in cached_pkg_wheels:
                try:
                    _, _, _, wheel_tags = parse_wheel_filename(wheel)
                    if wheel_tags.intersection(supported_tags):
                        is_cached = True
                        break
                except ValueError as error:
                    print(
                        f"[WARNING] Skipping invalid wheel filename {wheel!r}: {error}"
                    )
        if is_cached:
            continue

        pkg_wheels = reference_wheel_dict_normalized.get(w_key)
        if pkg_wheels:
            if not (len(pkg_wheels) == 1 and pkg_wheels[0].endswith("-none-any.whl")):
                # not pure python
                build_packages.append(f"{name}=={version}")
        else:
            # something is wrong on the ha side, probably unpinned or forgotten
            # assuming pure python
            print(
                f"[WARNING] No reference wheel was found for {name}=={version}; "
                "assuming the package is pure Python and does not need building."
            )

    return build_packages


async def get_wheels(url: str) -> list[str]:
    async with aiohttp.ClientSession() as session:
        html = await fetch_text(session, url)

    return ahref_wheels_pattern.findall(html)


async def fetch_requirements(ha_version: str) -> dict[str, str]:
    base_url = CORE_BASE_URL_TEMPLATE.format(version=ha_version)

    async with aiohttp.ClientSession() as session:
        tasks = {
            path: fetch_text(session, f"{base_url}/{path}")
            for path in REQUIREMENT_FILES
        }
        return dict(zip(tasks, await asyncio.gather(*tasks.values())))


async def amain() -> None:
    parser = argparse.ArgumentParser(
        description="Resolver",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    parser.add_argument(
        "-o",
        "--output",
        type=str,
        required=True,
        help="Output file",
    )

    parser.add_argument(
        "--ha-version",
        type=str,
        required=True,
        help="HA Version",
    )

    parser.add_argument(
        "--reference-wheels-url",
        type=str,
        required=True,
        help="Reference Wheels URL",
    )

    parser.add_argument(
        "--cached-wheels-url",
        type=str,
        required=False,
        help="Cached Wheels URL",
    )

    args = parser.parse_args()

    packages = await resolve_build_packages(
        ha_version=args.ha_version,
        reference_wheels_url=args.reference_wheels_url,
        cached_wheels_url=args.cached_wheels_url,
    )

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(packages), encoding="utf-8")


def main() -> None:
    asyncio.run(amain())
