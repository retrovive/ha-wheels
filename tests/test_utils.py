import asyncio
import platform
import subprocess
import sys
import time
from typing import TYPE_CHECKING, Self, cast

import pytest

from ha_wheels import utils as utils_module

if TYPE_CHECKING:
    from aiohttp import ClientSession


def test_get_target_platform_uses_target_platform_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TARGETPLATFORM", "linux/arm/v7")

    assert utils_module.get_target_platform() == "linux/arm/v7"


@pytest.mark.parametrize(
    ("machine", "expected"),
    [
        ("armv7l", "linux/arm/v7"),
        ("armv6l", "linux/arm/v6"),
        ("i686", "linux/386"),
    ],
)
def test_get_target_platform_maps_linux_architecture(
    monkeypatch: pytest.MonkeyPatch, machine: str, expected: str
) -> None:
    monkeypatch.delenv("TARGETPLATFORM", raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: machine)

    assert utils_module.get_target_platform() == expected


def test_run_cmd_captures_output() -> None:
    result = utils_module.run_cmd(sys.executable, "-c", "print('ok')")

    assert result.stdout == "ok\n"
    assert result.returncode == 0


def test_run_cmd_raises_for_failed_command() -> None:
    with pytest.raises(subprocess.CalledProcessError):
        utils_module.run_cmd(sys.executable, "-c", "raise SystemExit(1)")


def test_run_cmd_times_out_after_stdout_closes() -> None:
    with pytest.raises(subprocess.TimeoutExpired) as error:
        utils_module.run_cmd(
            sys.executable,
            "-u",
            "-c",
            "import os, time; print('before'); os.close(1); os.close(2); time.sleep(2)",
            timeout=0.1,
        )

    assert error.value.timeout == 0.1
    assert error.value.output == "before\n"


def test_run_cmd_prints_output_as_it_arrives(monkeypatch: pytest.MonkeyPatch) -> None:
    writes: list[tuple[str, float]] = []

    class OutputSink:
        def write(self, text: str) -> None:
            writes.append((text, time.monotonic()))

        def flush(self) -> None:
            pass

        @property
        def encoding(self) -> str:
            return "utf-8"

    monkeypatch.setattr(sys, "stdout", OutputSink())
    result = utils_module.run_cmd(
        sys.executable,
        "-u",
        "-c",
        "import time; print('first'); time.sleep(0.3); print('second')",
        print_output=True,
    )

    assert result.stdout == "first\nsecond\n"
    first_write = next(timestamp for text, timestamp in writes if text == "first\n")
    second_write = next(timestamp for text, timestamp in writes if text == "second\n")
    assert second_write - first_write >= 0.2


def test_fetch_text_retries_on_transient_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statuses = [429, 503, 200]
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    class FakeResponse:
        def __init__(self, status: int) -> None:
            self.status = status
            self.headers: dict[str, str] = {"Retry-After": "1"} if status == 429 else {}

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_: object) -> None:
            pass

        def raise_for_status(self) -> None:
            if self.status >= 400:
                raise RuntimeError(f"HTTP {self.status}")

        async def text(self) -> str:
            return "ok"

    class FakeSession:
        def get(self, _url: str) -> FakeResponse:
            return FakeResponse(statuses.pop(0))

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    result = asyncio.run(
        utils_module.fetch_text(cast("ClientSession", FakeSession()), "https://example.com")
    )

    assert result == "ok"
    assert sleeps == [1.0, 4.0]


def test_fetch_text_does_not_retry_on_404(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    class FakeResponse:
        def __init__(self) -> None:
            self.status = 404
            self.headers: dict[str, str] = {}

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_: object) -> None:
            pass

        def raise_for_status(self) -> None:
            raise RuntimeError("HTTP 404")

        async def text(self) -> str:
            return ""

    class FakeSession:
        def get(self, _url: str) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    with pytest.raises(RuntimeError, match="HTTP 404"):
        asyncio.run(
            utils_module.fetch_text(cast("ClientSession", FakeSession()), "https://example.com")
        )

    assert sleeps == []


def test_ahref_wheels_pattern_matches_with_and_without_hash_fragment() -> None:
    html = (
        '<a href="https://example.com/releases/foo-1.0.0-cp314-cp314-musllinux_1_2_armv6l.whl#sha256=deadbeef">foo</a>'
        '<a href="bar-2.0.0-cp314-cp314-musllinux_1_2_i686.whl">bar</a>'
        "<a href='/index/baz-3.0.0-py3-none-any.whl#md5=1234'>baz</a>"
    )

    assert utils_module.ahref_wheels_pattern.findall(html) == [
        "foo-1.0.0-cp314-cp314-musllinux_1_2_armv6l.whl",
        "bar-2.0.0-cp314-cp314-musllinux_1_2_i686.whl",
        "baz-3.0.0-py3-none-any.whl",
    ]
