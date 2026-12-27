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


def test_resolve_patch_config_preserves_common_settings_when_platform_omits_them() -> (
    None
):
    package_config = {
        "common": {
            "patchFiles": ["common.patch"],
            "env": ["FOO=1"],
            "run": "./prebuild.sh",
            "requirementSpecifiers": "pkg @ git+https://example.com/pkg@{version}",
        },
        "linux/arm/v7": {
            "patchFiles": ["armv7.patch"],
            "env": ["BAR=2"],
        },
    }

    resolved = patch_package_module.resolve_patch_config(
        package_config, "linux/arm/v7"
    )

    assert resolved == {
        "patch_files": ["common.patch", "armv7.patch"],
        "env": ["FOO=1", "BAR=2"],
        "run": "./prebuild.sh",
        "requirement_specifiers": "pkg @ git+https://example.com/pkg@{version}",
    }


def test_resolve_patch_config_allows_platform_override() -> None:
    package_config = {
        "common": {
            "run": "./common.sh",
            "requirementSpecifiers": "pkg @ git+https://example.com/common@{version}",
        },
        "linux/386": {
            "run": "./i686.sh",
            "requirementSpecifiers": "pkg @ git+https://example.com/i686@{version}",
        },
    }

    resolved = patch_package_module.resolve_patch_config(package_config, "linux/386")

    assert resolved["run"] == "./i686.sh"
    assert (
        resolved["requirement_specifiers"]
        == "pkg @ git+https://example.com/i686@{version}"
    )


def test_patch_package_cleans_stale_state_on_keyboard_interrupt(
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
    state_file = state_dir / "example-package.json"
    state_file.write_text(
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

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(patch_package_module, "run_cmd", interrupt)

    with pytest.raises(KeyboardInterrupt):
        patch_package_module.patch_package("example-package==1.2.3", [patch_name])

    assert not source_dir.exists()
    assert not state_file.exists()
