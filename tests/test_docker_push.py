# Copyright (c) 2024-2026 Camptocamp.  All rights reserved.

"""Test the Docker image push with its retry on transient errors."""

import subprocess
import time

import pytest

import tag_publish.configuration
from tag_publish.publish import _docker_push

_DIGEST = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
_IMAGE = "ghcr.io/camptocamp/example:1.2.3"


def _record_sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    return sleeps


def _always_fail(monkeypatch: pytest.MonkeyPatch, calls: list[list[str]]) -> None:
    def fake_run(command, *args, **kwargs):
        calls.append(list(command))
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="unknown blob\n")

    monkeypatch.setattr(subprocess, "run", fake_run)


def test_docker_push_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    sleeps = _record_sleeps(monkeypatch)

    def fake_run(command, *args, **kwargs):
        calls.append(list(command))
        return subprocess.CompletedProcess(
            command, 0, stdout=f"1.2.3: digest: {_DIGEST} size: 855\n", stderr=""
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert _docker_push(_IMAGE, {}) == _DIGEST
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
    assert _docker_push(_IMAGE, {}) == _DIGEST
    assert calls == [["docker", "push", _IMAGE], ["docker", "push", _IMAGE]]
    assert sleeps == [10]


def test_docker_push_persistent_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[list[str]] = []
    sleeps = _record_sleeps(monkeypatch)
    _always_fail(monkeypatch, calls)

    with pytest.raises(subprocess.CalledProcessError):
        _docker_push(_IMAGE, {})
    assert calls == [["docker", "push", _IMAGE]] * tag_publish.configuration.DOCKER_PUSH_ATTEMPTS_DEFAULT
    assert sleeps == tag_publish.configuration.DOCKER_PUSH_RETRY_BACKOFF_DEFAULT
    # The output of Docker is not lost when the push fails
    captured = capsys.readouterr()
    assert "unknown blob" in captured.out + captured.err
    assert "retrying" in captured.out


def test_docker_push_custom_attempts_and_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    sleeps = _record_sleeps(monkeypatch)
    _always_fail(monkeypatch, calls)

    with pytest.raises(subprocess.CalledProcessError):
        _docker_push(_IMAGE, {"push_attempts": 2, "push_retry_backoff_seconds": [5]})
    assert calls == [["docker", "push", _IMAGE]] * 2
    assert sleeps == [5]


def test_docker_push_backoff_shorter_than_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    # More attempts than backoff values must not raise an IndexError, the last delay is repeated
    calls: list[list[str]] = []
    sleeps = _record_sleeps(monkeypatch)
    _always_fail(monkeypatch, calls)

    with pytest.raises(subprocess.CalledProcessError):
        _docker_push(_IMAGE, {"push_attempts": 4, "push_retry_backoff_seconds": [7]})
    assert calls == [["docker", "push", _IMAGE]] * 4
    assert sleeps == [7, 7, 7]


def test_docker_push_single_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    sleeps = _record_sleeps(monkeypatch)
    _always_fail(monkeypatch, calls)

    with pytest.raises(subprocess.CalledProcessError):
        _docker_push(_IMAGE, {"push_attempts": 1})
    assert calls == [["docker", "push", _IMAGE]]
    assert sleeps == []
