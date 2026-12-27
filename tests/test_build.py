import json
from pathlib import Path

import pytest

from ha_wheels import build as build_module


@pytest.mark.parametrize("platform", ["linux/arm/v7", "linux/arm/v6", "linux/386"])
def test_get_build_context_uses_patched_source_for_configured_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    patches_path = tmp_path / "patches.json"
    patches_path.write_text(
        json.dumps(
            {
                "example-package==1.2.3": {
                    "common": {"patchFiles": ["example-package-1.2.3-common.patch"]},
                    platform: {},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(build_module, "PATCHES_JSON_PATH", patches_path)
    monkeypatch.setattr(
        build_module, "pip_compile", lambda *_, **__: "example-package==1.2.3\nfoo==1.0"
    )
    monkeypatch.setattr(build_module, "get_target_platform", lambda: platform)
    patched_dir = tmp_path / "patched"
    monkeypatch.setattr(
        build_module,
        "patch_package",
        lambda specifier, patches: (
            patched_dir if patches == ["example-package-1.2.3-common.patch"] else None
        ),
    )

    context = build_module.get_build_context(
        requirement_specifiers="example-package foo"
    )

    bulk_group = context["builds"][0]
    expected_patched_requirement = f"example-package @ file://{patched_dir}"
    assert expected_patched_requirement in bulk_group["requirements"]
    assert "foo==1.0" in bulk_group["requirements"]


@pytest.mark.parametrize(
    ("platform", "platform_patch", "platform_setting"),
    [
        (
            "linux/arm/v7",
            "example-package-1.2.3-linux-arm-v7.patch",
            "arm=true",
        ),
        (
            "linux/arm/v6",
            "example-package-1.2.3-linux-arm-v6.patch",
            "armv6=true",
        ),
        (
            "linux/386",
            "example-package-1.2.3-linux-386.patch",
            "386=true",
        ),
    ],
)
def test_get_build_context_combines_common_and_platform_config_settings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    platform_patch: str,
    platform_setting: str,
) -> None:
    patches_path = tmp_path / "patches.json"
    patches_path.write_text(
        json.dumps(
            {
                "example-package==1.2.3": {
                    "common": {
                        "patchFiles": ["example-package-1.2.3-common.patch"],
                        "configSettings": ["common=true"],
                    },
                    platform: {
                        "patchFiles": [platform_patch],
                        "configSettings": [platform_setting],
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(build_module, "PATCHES_JSON_PATH", patches_path)
    monkeypatch.setattr(
        build_module, "pip_compile", lambda *_, **__: "example-package==1.2.3"
    )
    monkeypatch.setattr(build_module, "get_target_platform", lambda: platform)
    patched_dir = tmp_path / "patched"
    calls = []
    monkeypatch.setattr(
        build_module,
        "patch_package",
        lambda specifier, patches: calls.append((specifier, patches)) or patched_dir,
    )

    context = build_module.get_build_context(requirement_specifiers="example-package")
    requirements = context["builds"][0]

    expected_calls = [
        (
            "example-package==1.2.3",
            [
                "example-package-1.2.3-common.patch",
                platform_patch,
            ],
        )
    ]
    expected_requirement = f"example-package @ file://{patched_dir}"

    assert calls == expected_calls
    assert requirements["requirements"] == [expected_requirement]


def test_get_build_context_leaves_unconfigured_package_unpatched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patches_path = tmp_path / "patches.json"
    patches_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(build_module, "PATCHES_JSON_PATH", patches_path)
    monkeypatch.setattr(
        build_module, "pip_compile", lambda *_, **__: "example-package==1.2.3"
    )
    monkeypatch.setattr(
        build_module, "patch_package", lambda *_: pytest.fail("unexpected patch")
    )

    context = build_module.get_build_context(requirement_specifiers="example-package")

    assert context["builds"][0]["requirements"] == ["example-package==1.2.3"]


def test_build_requires_requirements() -> None:
    with pytest.raises(ValueError, match="Specify at least one"):
        build_module.build("wheelhouse")


def test_build_cli_accepts_requirements_file_without_specifiers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "sys.argv", ["build", "--wheel-dir", "wheelhouse", "-r", "requirements.txt"]
    )
    calls = []
    monkeypatch.setattr(build_module, "build", lambda **kwargs: calls.append(kwargs))

    build_module.main()

    assert calls == [
        {
            "wheel_dir": "wheelhouse",
            "requirements_file": "requirements.txt",
            "requirement_specifiers": None,
        }
    ]


def test_build_cli_passes_arguments_to_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "sys.argv",
        [
            "build",
            "--wheel-dir",
            "wheelhouse",
            "example-package==1.2.3",
            "-r",
            "requirements.txt",
        ],
    )
    calls = []
    monkeypatch.setattr(build_module, "build", lambda **kwargs: calls.append(kwargs))

    build_module.main()

    assert calls == [
        {
            "wheel_dir": "wheelhouse",
            "requirements_file": "requirements.txt",
            "requirement_specifiers": "example-package==1.2.3",
        }
    ]


def test_build_passes_only_target_packages_to_no_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        build_module,
        "get_build_context",
        lambda *_, **__: {
            "builds": [
                {
                    "packages": ["shapely", "cffi"],
                    "requirements": ["shapely==2.2.0", "cffi==2.0.0"],
                    "build_env": {},
                }
            ]
        },
    )
    calls = []
    monkeypatch.setattr(
        build_module, "run_cmd", lambda *args, **kwargs: calls.append((args, kwargs))
    )

    build_module.build(tmp_path / "wheelhouse", requirement_specifiers="shapely cffi")

    pip_args = calls[0][0]
    no_binary_idx = pip_args.index("--no-binary")
    assert pip_args[no_binary_idx + 1] == "shapely,cffi"


def test_get_build_context_copies_patched_tree_before_prebuild_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patches_path = tmp_path / "patches.json"
    patches_path.write_text(
        json.dumps(
            {
                "curl-cffi": {
                    "common": {
                        "patchFiles": ["curl-cffi.patch"],
                        "run": "./prebuild.sh",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    patched_dir = tmp_path / "cached-curl-cffi"
    patched_dir.mkdir()
    (patched_dir / "marker.txt").write_text("clean", encoding="utf-8")

    monkeypatch.setattr(build_module, "PATCHES_JSON_PATH", patches_path)
    monkeypatch.setattr(
        build_module, "pip_compile", lambda *_, **__: "curl-cffi==0.16.3"
    )
    monkeypatch.setattr(build_module, "get_target_platform", lambda: "linux/arm64")
    monkeypatch.setattr(build_module, "patch_package", lambda *_: patched_dir)
    monkeypatch.setattr(
        build_module,
        "pip_download_unpack",
        lambda *_: pytest.fail("should copy patched_dir instead of downloading"),
    )

    cwds = []

    def fake_run_cmd(*args, cwd=None, **kwargs):
        assert cwd is not None
        cwd_path = Path(cwd)
        cwds.append(cwd_path)
        (cwd_path / "marker.txt").write_text("mutated", encoding="utf-8")

    monkeypatch.setattr(build_module, "run_cmd", fake_run_cmd)

    context = build_module.get_build_context(requirement_specifiers="curl-cffi")

    assert len(cwds) == 1
    assert cwds[0] != patched_dir
    assert (patched_dir / "marker.txt").read_text(encoding="utf-8") == "clean"
    assert context["builds"][0]["requirements"] == [f"curl-cffi @ file://{cwds[0]}"]


def test_get_build_context_strips_empty_pip_extra_index_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patches_path = tmp_path / "patches.json"
    patches_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(build_module, "PATCHES_JSON_PATH", patches_path)
    monkeypatch.setattr(build_module, "pip_compile", lambda *_, **__: "foo==1.0")
    monkeypatch.setenv("PIP_EXTRA_INDEX_URL", "")

    context = build_module.get_build_context(requirement_specifiers="foo")

    assert "PIP_EXTRA_INDEX_URL" not in context["builds"][0]["build_env"]
