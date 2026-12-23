# Copyright (c) 2024-2026 Camptocamp.  All rights reserved.

"""Test the published artifacts reported by the repository dispatch event."""

import subprocess
import sys
from typing import TYPE_CHECKING, cast

import pytest

import tag_publish
import tag_publish.publish
from tag_publish.cli import main
from tag_publish.lib import oidc
from tag_publish.publish import docker

if TYPE_CHECKING:
    from tag_publish.configuration import Configuration, Docker, DockerImage, DockerRepository

_DIGEST = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


class _Repos:
    def __init__(self, events: list[dict[str, object]]) -> None:
        self.events = events

    def create_dispatch_event(self, **kwargs: object) -> None:
        self.events.append(kwargs)


class _Rest:
    def __init__(self, events: list[dict[str, object]]) -> None:
        self.repos = _Repos(events)


class _Client:
    def __init__(self, events: list[dict[str, object]]) -> None:
        self.rest = _Rest(events)


class _Github:
    """Stand in for the `GH` class, recording the dispatch events."""

    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []
        self.github = _Client(self.events)
        self.owner = "camptocamp"
        self.repository = "example"
        self.default_branch = "master"


def _run_main(monkeypatch: pytest.MonkeyPatch, pip_result: bool, github: _Github) -> None:
    # The permissions check is skipped on a local run, make the test independent of the
    # `GITHUB_REF` of the CI environment.
    monkeypatch.delenv("GITHUB_REF", raising=False)
    monkeypatch.setattr(tag_publish, "GH", lambda: github)
    monkeypatch.setattr(
        tag_publish,
        "get_config",
        lambda: cast("Configuration", {"pypi": {"packages": [{}]}, "dispatch": [{}]}),
    )
    monkeypatch.setattr(tag_publish, "get_security_md", lambda *_args: object())
    monkeypatch.setattr(tag_publish.publish, "pip", lambda *_args: pip_result)
    monkeypatch.setattr(oidc, "pypi_login", lambda: True)
    monkeypatch.setattr(sys, "argv", ["tag-publish", "--type=tag", "--version=1.2.3"])

    main()


def test_no_dispatch_event_when_a_publication_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    github = _Github()

    with pytest.raises(SystemExit) as error:
        _run_main(monkeypatch, False, github)

    assert error.value.code == 1
    assert github.events == []


def test_dispatch_event_lists_the_published_artifacts(monkeypatch: pytest.MonkeyPatch) -> None:
    github = _Github()
    _run_main(monkeypatch, True, github)

    assert len(github.events) == 1
    event = cast("dict[str, object]", github.events[0])
    assert event["data"] == {
        "event_type": "published",
        "client_payload": {
            "content": {
                "version": "1.2.3",
                "version_type": "tag",
                "repository": "camptocamp/example",
                "items": [{"type": "pypi", "folder": "."}],
            }
        },
    }


class _DockerCalls:
    def __init__(self, fail_push: bool) -> None:
        self.fail_push = fail_push

    def run(self, command: list[str], *args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        if command[:2] == ["docker", "push"]:
            if self.fail_push:
                raise subprocess.CalledProcessError(1, command)
            return subprocess.CompletedProcess(command, 0, stdout=f"1.2.3: digest: {_DIGEST}\n", stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")


def _run_docker(monkeypatch: pytest.MonkeyPatch, fail_push: bool) -> list[tag_publish.PublishedPayload]:
    monkeypatch.setattr(subprocess, "run", _DockerCalls(fail_push).run)
    monkeypatch.setattr(tag_publish, "download_application", lambda *_args, **_kwargs: None)

    published: list[tag_publish.PublishedPayload] = []
    docker(
        cast("DockerRepository", {"host": "ghcr.io"}),
        cast("Docker", {}),
        "github",
        cast("DockerImage", {"name": "camptocamp/example", "sbom": False}),
        "latest",
        ["1.2.3"],
        [],
        published,
    )
    return published


def test_docker_lists_the_pushed_image(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_docker(monkeypatch, False) == [
        {"type": "docker", "repository": "ghcr.io", "image": "camptocamp/example", "tag": "1.2.3"}
    ]


def test_docker_does_not_list_an_unpushed_image(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_docker(monkeypatch, True) == []
