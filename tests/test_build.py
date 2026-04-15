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


def test_build_rejects_pure_python_wheel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        build_module,
        "get_build_context",
        lambda *_: {
            "builds": [
                {
                    "requirements": ["example-package==1.2.3"],
                    "build_env": {},
                    "skip_auditwheel": True,
                }
            ]
        },
    )

    def create_wheel(*args, **kwargs):
        wheel_dir = Path(args[args.index("--wheel-dir") + 1])
        wheel_dir.mkdir(parents=True)
        (wheel_dir / "example_package-1.2.3-py3-none-any.whl").touch()

    monkeypatch.setattr(build_module, "run_cmd", create_wheel)

    with pytest.raises(ValueError, match="pure-Python package"):
        build_module.build(
            str(tmp_path / "wheelhouse"), requirement_specifiers="example-package"
        )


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
