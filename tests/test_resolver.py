import asyncio
from pathlib import Path

import pytest
from packaging.tags import sys_tags

from ha_wheels import resolver as resolver_module


@pytest.mark.parametrize(
    ("compiled", "wheels"),
    [
        (
            "foo==1.2.3\nbar==2.0.0\nuv==3.0.0",
            [
                "foo-1.2.3-cp314-cp314-linux_armv7l.whl",
                "bar-2.0.0-py3-none-any.whl",
            ],
        ),
        (
            "foo==1.2.3\nbar==2.0.0\nuv==3.0.0",
            [
                "foo-1.2.3-cp314-cp314-linux_x86_64.whl",
                "bar-2.0.0-py3-none-any.whl",
            ],
        ),
    ],
)
def test_selects_compiled_packages_with_non_pure_wheels(
    compiled: str, wheels: list[str]
) -> None:
    assert resolver_module.get_build_packages(compiled, wheels) == ["foo==1.2.3"]


@pytest.mark.parametrize(
    ("requirement", "wheel", "expected"),
    [
        (
            "foo-bar==1.2.3",
            "foo_bar-1.2.3-cp314-cp314-linux_armv7l.whl",
            ["foo-bar==1.2.3"],
        ),
        (
            "my.package==2.0.1",
            "my_package-2.0.1-cp314-cp314-linux_armv7l.whl",
            ["my.package==2.0.1"],
        ),
    ],
)
def test_normalizes_package_names_when_matching_wheels(
    requirement: str, wheel: str, expected: list[str]
) -> None:
    assert resolver_module.get_build_packages(requirement, [wheel]) == expected


@pytest.mark.parametrize(
    "wheels",
    [
        [],
        ["foo-1.2.3-py3-none-any.whl"],
        ["foo-9.9.9-cp314-cp314-linux_armv7l.whl"],
    ],
)
def test_treats_missing_or_pure_wheel_as_not_compiled(wheels: list[str]) -> None:
    assert resolver_module.get_build_packages("foo==1.2.3", wheels) == []


def test_resolver_requires_main_requirements_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fetch_requirements(version):
        return {"requirements.txt": "foo==1.2.3"}

    async def get_wheels(url):
        return []

    monkeypatch.setattr(resolver_module, "fetch_requirements", fetch_requirements)
    monkeypatch.setattr(resolver_module, "get_wheels", get_wheels)

    with pytest.raises(RuntimeError, match="requirements_all.txt"):
        asyncio.run(
            resolver_module.resolve_build_packages("2026.3.0", "http://p/wheels")
        )


def test_skips_packages_with_compatible_cached_reference_wheels() -> None:
    compatible_tag = next(iter(sys_tags()))
    wheel = f"foo-1.2.3-{compatible_tag}.whl"

    assert (
        resolver_module.get_build_packages(
            "foo==1.2.3",
            ["foo-1.2.3-cp314-cp314-linux_armv7l.whl"],
            [wheel],
        )
        == []
    )


def test_resolver_cli_writes_resolved_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "requirements.txt"
    monkeypatch.setattr(
        "sys.argv",
        [
            "resolver",
            "-o",
            str(output),
            "--ha-version",
            "2026.3.0",
            "--reference-wheels-url",
            "http://p/wheels",
        ],
    )

    async def resolve_build_packages(
        ha_version, reference_wheels_url, cached_wheels_url
    ):
        assert ha_version == "2026.3.0"
        assert reference_wheels_url == "http://p/wheels"
        assert cached_wheels_url is None
        return ["example-package==1.2.3", "another-package==2.0.0"]

    monkeypatch.setattr(
        resolver_module, "resolve_build_packages", resolve_build_packages
    )

    resolver_module.main()

    assert output.read_text(encoding="utf-8") == (
        "example-package==1.2.3\nanother-package==2.0.0"
    )


def test_resolver_cli_passes_cached_wheels_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "requirements.txt"
    monkeypatch.setattr(
        "sys.argv",
        [
            "resolver",
            "-o",
            str(output),
            "--ha-version",
            "2026.3.0",
            "--reference-wheels-url",
            "http://p/wheels",
            "--cached-wheels-url",
            "http://p/cached-wheels",
        ],
    )

    async def resolve_build_packages(
        ha_version, reference_wheels_url, cached_wheels_url
    ):
        assert ha_version == "2026.3.0"
        assert reference_wheels_url == "http://p/wheels"
        assert cached_wheels_url == "http://p/cached-wheels"
        return ["example-package==1.2.3"]

    monkeypatch.setattr(
        resolver_module, "resolve_build_packages", resolve_build_packages
    )

    resolver_module.main()

    assert output.read_text(encoding="utf-8") == "example-package==1.2.3"
