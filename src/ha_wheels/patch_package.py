import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from .utils import (
    PATCHES_DIR,
    ROOT_DIR,
    get_target_platform,
    pip_download_unpack,
    run_cmd,
)

PATCHED_PACKAGES_DIR = ROOT_DIR / ".venv/lib/patched-packages"
PATCH_STATE_DIR = PATCHED_PACKAGES_DIR / ".patch-state"
PATCHES_JSON_PATH = PATCHES_DIR / "patches.json"


def patch_package(requirement_specifier: str, patch_files: list[str]) -> Path:
    package, separator, version = requirement_specifier.partition("==")
    if not separator or not package or not version:
        raise ValueError(
            f"Invalid requirement specifier {requirement_specifier!r}; expected package==version."
        )
    if not patch_files:
        raise ValueError(f"No patch files were provided for {requirement_specifier}.")

    source_dir = PATCHED_PACKAGES_DIR / package
    state_path = PATCH_STATE_DIR / f"{package}.json"
    state = {
        "requirement_specifier": requirement_specifier,
        "patches": [
            {
                "file": patch_file,
                "sha256": hashlib.sha256(
                    (PATCHES_DIR / patch_file).read_bytes()
                ).hexdigest(),
            }
            for patch_file in patch_files
        ],
    }
    if source_dir.is_dir() and state_path.is_file():
        if json.loads(state_path.read_text(encoding="utf-8")) == state:
            return source_dir
        shutil.rmtree(source_dir)
    elif source_dir.exists():
        shutil.rmtree(source_dir)

    state_path.unlink(missing_ok=True)
    source_dir.mkdir(parents=True, exist_ok=True)

    try:
        source_dir = pip_download_unpack(requirement_specifier, source_dir)

        for patch_file in patch_files:
            patch_path = PATCHES_DIR / patch_file
            run_cmd(
                "git",
                "--git-dir=/dev/null",
                "apply",
                "-v",
                str(patch_path),
                cwd=source_dir,
                print_output=True,
            )

        PATCH_STATE_DIR.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        return source_dir

    except BaseException:
        shutil.rmtree(source_dir, ignore_errors=True)
        state_path.unlink(missing_ok=True)
        raise


def resolve_patch_config(
    package_config: dict[str, Any], platform: str
) -> dict[str, Any]:
    resolved_config: dict[str, Any] = {"patch_files": [], "env": []}

    for config in (package_config.get("common"), package_config.get(platform)):
        if not config:
            continue
        resolved_config["patch_files"].extend(config.get("patchFiles", []))
        if config.get("env"):
            resolved_config["env"].extend(config["env"])
        if config.get("requirementSpecifiers") is not None:
            resolved_config["requirement_specifiers"] = config[
                "requirementSpecifiers"
            ]
        if config.get("run") is not None:
            resolved_config["run"] = config["run"]

    return resolved_config


def main() -> None:
    parser = argparse.ArgumentParser(description="Download and patch a source package")
    parser.add_argument(
        "requirement_specifier",
        help="Package specifier, e.g. example-package==1.0.0",
    )
    args = parser.parse_args()

    platform = get_target_platform()
    patches = json.loads(PATCHES_JSON_PATH.read_text(encoding="utf-8"))

    package_config = patches.get(args.requirement_specifier, {})
    resolved_config = resolve_patch_config(package_config, platform)
    patch_files = resolved_config.get("patch_files", [])

    patch_package(args.requirement_specifier, patch_files)


if __name__ == "__main__":
    main()
