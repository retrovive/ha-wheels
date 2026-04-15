import hashlib
import json
from pathlib import Path

import pytest

from ha_wheels import patch_package as patch_package_module


@pytest.mark.parametrize(
    "requirement_specifier",
    ["example-package", "example-package=1.2.3", "==1.2.3"],
)
def test_rejects_invalid_requirement_specifier(requirement_specifier: str) -> None:
    with pytest.raises(ValueError, match="expected package==version"):
        patch_package_module.patch_package(requirement_specifier, [])


@pytest.mark.parametrize(
    ("platform", "platform_patch"),
    [
        ("linux/arm/v7", "example-package-1.2.3-linux-arm-v7.patch"),
        ("linux/arm/v6", "example-package-1.2.3-linux-arm-v6.patch"),
        ("linux/386", "example-package-1.2.3-linux-386.patch"),
    ],
)
def test_cli_collects_common_and_platform_patches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    platform_patch: str,
) -> None:
    patches_path = tmp_path / "patches.json"
    patches_path.write_text(
        json.dumps(
            {
                "example-package==1.2.3": {
                    "common": {"patchFiles": ["example-package-1.2.3-common.patch"]},
                    platform: {"patchFiles": [platform_patch]},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(patch_package_module, "PATCHES_JSON_PATH", patches_path)
    monkeypatch.setattr(patch_package_module, "get_target_platform", lambda: platform)
    monkeypatch.setattr("sys.argv", ["patch-package", "example-package==1.2.3"])
    calls = []
    monkeypatch.setattr(
        patch_package_module,
        "patch_package",
        lambda specifier, files: calls.append((specifier, files)),
    )

    patch_package_module.main()

    assert calls == [
        (
            "example-package==1.2.3",
            ["example-package-1.2.3-common.patch", platform_patch],
        )
    ]


def test_rebuilds_when_patch_contents_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patched_packages = tmp_path / "patched-packages"
    patch_dir = tmp_path / "patches"
    patch_dir.mkdir()
    patch_name = "example-package-1.2.3-source.patch"
    (patch_dir / patch_name).write_text("new patch", encoding="utf-8")
    source_dir = patched_packages / "example-package"
    source_dir.mkdir(parents=True)
    state_dir = patched_packages / ".patch-state"
    state_dir.mkdir()
    (state_dir / "example-package.json").write_text(
        json.dumps(
            {
                "requirement_specifier": "example-package==1.2.3",
                "patches": [
                    {
                        "file": patch_name,
                        "sha256": hashlib.sha256(b"old patch").hexdigest(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(patch_package_module, "PATCHED_PACKAGES_DIR", patched_packages)
    monkeypatch.setattr(patch_package_module, "PATCH_STATE_DIR", state_dir)
    monkeypatch.setattr(patch_package_module, "PATCHES_DIR", patch_dir)
    monkeypatch.setattr(
        patch_package_module,
        "pip_download_unpack",
        lambda requirements, destination: Path(destination),
    )
    calls = []

    def stop_rebuild(*args, **kwargs):
        calls.append(args)
        raise RuntimeError("rebuild started")

    monkeypatch.setattr(patch_package_module, "run_cmd", stop_rebuild)
    with pytest.raises(RuntimeError, match="rebuild started"):
        patch_package_module.patch_package("example-package==1.2.3", [patch_name])

    assert calls
    assert not source_dir.exists()
