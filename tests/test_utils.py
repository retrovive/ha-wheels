import platform
import subprocess
import sys
import time

import pytest

from ha_wheels import utils as utils_module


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
