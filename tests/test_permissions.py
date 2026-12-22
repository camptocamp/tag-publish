# Copyright (c) 2024-2026 Camptocamp.  All rights reserved.

"""Test the dynamic verification of the publishing permissions."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import githubkit.exception
import pytest

import tag_publish
import tag_publish.permissions
from tag_publish.cli import main
from tag_publish.permissions import (
    check,
    is_fork_pull_request,
    probe_contents,
    probe_packages,
    required_features,
)

if TYPE_CHECKING:
    from tag_publish.configuration import Configuration


def test_required_features_docker() -> None:
    config = cast("Configuration", {"docker": {"images": [{"name": "Camptocamp/Example"}]}, "dispatch": [{}]})
    id_token, contents, paths = required_features(config, "default", "camptocamp", "example")
    assert id_token == ["the Docker image SBOM attestations"]
    assert contents == ["the repository dispatch events"]
    assert paths == {"camptocamp/example": "the Docker image 'Camptocamp/Example'"}

    config = cast(
        "Configuration",
        {
            "docker": {
                "images": [{"name": "camptocamp/example", "group": "other", "sbom": False}],
                "repository": {"dockerhub": {}},
            },
        },
    )
    assert required_features(config, "default", "camptocamp", "example") == ([], [], {})
    id_token, _contents, paths = required_features(config, "other", "camptocamp", "example")
    assert id_token == []
    assert paths == {}


def test_required_features_helm_and_node(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "chart").mkdir()
    (tmp_path / "chart" / "Chart.yaml").write_text("name: my-chart\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    config = cast("Configuration", {"helm": {"packages": [{"folder": "chart"}]}, "node": {"packages": [{}]}})
    id_token, contents, paths = required_features(config, "default", "camptocamp", "example")
    assert id_token == ["the npm package provenance", "the Helm chart keyless signature"]
    assert contents == ["the Helm charts publishing on the GitHub releases and the index branch"]
    assert paths == {"camptocamp/example/my-chart": "the Helm chart 'my-chart'"}

    config = cast(
        "Configuration",
        {"helm": {"packages": [{"folder": "chart"}], "types": ["oci"], "oci": {"sign": False}}},
    )
    id_token, contents, _paths = required_features(config, "default", "camptocamp", "example")
    assert id_token == []
    assert contents == []


def _fake_request(routes: dict[str, Any]):
    def request(
        url: str,
        headers: dict[str, str] | None = None,
        data: dict[str, Any] | None = None,
    ) -> tuple[int, Any] | None:
        for prefix, result in routes.items():
            if url.startswith(prefix):
                return result
        raise AssertionError(f"unexpected request to {url}")

    return request


@pytest.mark.parametrize(
    ("permissions", "status"),
    [
        ((200, {"actions": ["pull", "push"], "packages": []}), "ok"),
        ((200, {"actions": ["pull"], "packages": ["read"]}), "missing"),
        ((404, None), "unknown"),
    ],
)
def test_probe_packages(
    monkeypatch: pytest.MonkeyPatch,
    permissions: tuple[int, Any],
    status: str,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setattr(
        tag_publish.permissions,
        "_request",
        _fake_request(
            {"https://ghcr.io/token": (200, {"token": "registry-token"}), "https://ghcr.io/v2/": permissions}
        ),
    )
    assert probe_packages("camptocamp/example")[0] == status


class _Failed(githubkit.exception.RequestFailed):
    """Stand in for a githubkit.RequestFailed with the minimal attributes used by the probe."""

    def __init__(self, status_code: int) -> None:
        self.response = SimpleNamespace(status_code=status_code)


def _github(dispatch_status: int | None = 422, rejected: bool = True) -> tag_publish.GH:
    def request(method: str, url: str, **kwargs: object) -> None:
        if rejected:
            raise _Failed(500 if dispatch_status is None else dispatch_status)

    def create_dispatch_event(**kwargs: object) -> None:
        return None

    return cast(
        "tag_publish.GH",
        SimpleNamespace(
            owner="camptocamp",
            repository="example",
            github=SimpleNamespace(
                request=request,
                rest=SimpleNamespace(repos=SimpleNamespace(create_dispatch_event=create_dispatch_event)),
            ),
        ),
    )


@pytest.mark.parametrize(
    ("dispatch_status", "rejected", "status"),
    [(422, True, "ok"), (403, True, "missing"), (500, True, "unknown"), (None, False, "unknown")],
)
def test_probe_contents(dispatch_status: int | None, rejected: bool, status: str) -> None:
    assert probe_contents(_github(dispatch_status, rejected))[0] == status


def _configure_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "ACTIONS_ID_TOKEN_REQUEST_URL", "https://token.actions.githubusercontent.com/x??service=x"
    )
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "request-token")
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    monkeypatch.setattr(
        tag_publish.permissions,
        "_request",
        _fake_request(
            {
                "https://token.actions.githubusercontent.com": (200, {"value": "ambient-token"}),
                "https://ghcr.io/token": (200, {"token": "registry-token"}),
                "https://ghcr.io/v2/": (200, {"actions": ["pull", "push"], "packages": []}),
            },
        ),
    )


def _config() -> "Configuration":
    return cast("Configuration", {"docker": {"images": [{"name": "camptocamp/example"}]}, "dispatch": [{}]})


def test_check_all_available(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _configure_probes(monkeypatch)
    assert check(_config(), "default", _github(), "pull_request")
    out = capsys.readouterr().out
    assert "::notice::All the permissions required by the publishing are available" in out


def test_check_oidc_missing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _configure_probes(monkeypatch)
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    assert not check(_config(), "default", _github(), "pull_request")
    out = capsys.readouterr().out
    assert "::error::The ambient OIDC identity is not available" in out


def test_check_packages_missing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _configure_probes(monkeypatch)
    monkeypatch.setattr(
        tag_publish.permissions,
        "_request",
        _fake_request(
            {
                "https://token.actions.githubusercontent.com": (200, {"value": "ambient-token"}),
                "https://ghcr.io/token": (200, {"token": "registry-token"}),
                "https://ghcr.io/v2/": (200, {"actions": ["pull"], "packages": ["read"]}),
            },
        ),
    )
    assert not check(_config(), "default", _github(), "pull_request")
    assert "add the permission `packages: write`" in capsys.readouterr().out


def test_check_inconclusive_does_not_block(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _configure_probes(monkeypatch)
    monkeypatch.setattr(
        tag_publish.permissions,
        "_request",
        _fake_request(
            {
                "https://token.actions.githubusercontent.com": (200, {"value": "ambient-token"}),
                "https://ghcr.io/token": (200, {"token": "registry-token"}),
                "https://ghcr.io/v2/": (503, None),
            },
        ),
    )
    assert check(_config(), "default", _github(), "pull_request")
    out = capsys.readouterr().out
    assert "::warning::" in out
    assert "::error::" not in out


def test_check_skipped_on_fork_pull_request(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    event_file = tmp_path / "event.json"
    event_file.write_text(
        json.dumps({"pull_request": {"head": {"repo": {"full_name": "someone-else/example"}}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    monkeypatch.setenv("GITHUB_REPOSITORY", "camptocamp/example")
    assert is_fork_pull_request()

    def unexpected_request(*args: object, **kwargs: object) -> None:
        raise AssertionError("no probe should be done on a fork pull request")

    monkeypatch.setattr(tag_publish.permissions, "_request", unexpected_request)
    assert check(_config(), "default", _github(), "pull_request")
    assert "cannot be checked on a pull request coming from a fork" in capsys.readouterr().out

    event_file.write_text(
        json.dumps({"pull_request": {"head": {"repo": {"full_name": "camptocamp/example"}}}}),
        encoding="utf-8",
    )
    assert not is_fork_pull_request()


def test_check_nothing_required(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    assert check(cast("Configuration", {}), "default", _github(), "pull_request")
    assert "skipping the check" in capsys.readouterr().out


def _dispatch_only_config() -> "Configuration":
    # Nothing published on a pull request with the defaults, then the main() run only reaches the
    # dispatch event, no build tool is required.
    return cast("Configuration", {"dispatch": [{}]})


def _check_fails(*_args: object) -> bool:
    return False


def _check_passes(*_args: object) -> bool:
    return True


def test_main_exits_when_a_permission_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tag_publish, "GH", _github)
    monkeypatch.setattr(tag_publish, "get_security_md", lambda *_args: object())
    monkeypatch.setattr(tag_publish, "get_config", _dispatch_only_config)
    monkeypatch.setattr(tag_publish.permissions, "check", _check_fails)
    monkeypatch.setenv("GITHUB_REF", "refs/pull/1/merge")
    monkeypatch.setattr("sys.argv", ["tag-publish"])

    with pytest.raises(SystemExit) as error:
        main()

    assert error.value.code == 1


def test_main_continues_when_the_permissions_are_available(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[dict[str, object]] = []

    def record(**kwargs: object) -> None:
        events.append(kwargs)

    github = _github()
    cast("Any", github).github.rest.repos.create_dispatch_event = record
    monkeypatch.setattr(tag_publish, "GH", lambda: github)
    monkeypatch.setattr(tag_publish, "get_security_md", lambda *_args: object())
    monkeypatch.setattr(tag_publish, "get_config", _dispatch_only_config)
    monkeypatch.setattr(tag_publish.permissions, "check", _check_passes)
    monkeypatch.setattr(tag_publish, "require_oidc_identity", _check_passes)
    monkeypatch.setenv("GITHUB_REF", "refs/pull/1/merge")
    monkeypatch.setattr("sys.argv", ["tag-publish"])

    main()

    assert len(events) == 1
