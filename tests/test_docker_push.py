# Copyright (c) 2024-2026 Camptocamp.  All rights reserved.

"""Test the Docker image push with its retry on transient errors."""

import subprocess
import time

import pytest

import tag_publish.publish
from tag_publish.publish import _docker_push

_DIGEST = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
_IMAGE = "ghcr.io/camptocamp/example:1.2.3"


def _record_sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    return sleeps


def test_docker_push_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    sleeps = _record_sleeps(monkeypatch)

    def fake_run(command, *args, **kwargs):
        calls.append(list(command))
        return subprocess.CompletedProcess(
            command, 0, stdout=f"1.2.3: digest: {_DIGEST} size: 855\n", stderr=""
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert _docker_push(_IMAGE) == _DIGEST
    assert calls == [["docker", "push", _IMAGE]]
    assert sleeps == []


def test_docker_push_transient_error_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    sleeps = _record_sleeps(monkeypatch)

    def fake_run(command, *args, **kwargs):
        calls.append(list(command))
        if len(calls) == 1:
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="unknown blob\n")
        return subprocess.CompletedProcess(
            command, 0, stdout=f"1.2.3: digest: {_DIGEST} size: 855\n", stderr=""
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert _docker_push(_IMAGE) == _DIGEST
    assert calls == [["docker", "push", _IMAGE], ["docker", "push", _IMAGE]]
    assert sleeps == [10]


def test_docker_push_persistent_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = []
    sleeps = _record_sleeps(monkeypatch)

    def fake_run(command, *args, **kwargs):
        calls.append(list(command))
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="unknown blob\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(subprocess.CalledProcessError):
        _docker_push(_IMAGE)
    assert calls == [["docker", "push", _IMAGE]] * tag_publish.publish.DOCKER_PUSH_ATTEMPTS
    assert sleeps == [10, 30]
    # The output of Docker is not lost when the push fails
    captured = capsys.readouterr()
    assert "unknown blob" in captured.out + captured.err
    assert "retrying" in captured.out
