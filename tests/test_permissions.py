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
from tag_publish.permissions import check, is_fork_pull_request, probe_packages, required_features

if TYPE_CHECKING:
    from tag_publish.configuration import Configuration


def test_required_features_docker() -> None:
    config = cast("Configuration", {"docker": {"images": [{"name": "camptocamp/example"}]}})
    requirements = required_features(config, "default", "camptocamp", "example")
    assert requirements["packages"] == {
        "camptocamp/example": "the Docker image 'camptocamp/example' pushed on ghcr.io"
    }
    assert requirements["id_token"] == ["the Docker image SBOM attestations"]
    assert requirements["contents"] == []

    config = cast(
        "Configuration",
        {"docker": {"images": [{"name": "camptocamp/example", "sbom": False}]}},
    )
    requirements = required_features(config, "default", "camptocamp", "example")
    assert requirements["id_token"] == []
    assert requirements["packages"] == {
        "camptocamp/example": "the Docker image 'camptocamp/example' pushed on ghcr.io"
    }


def test_required_features_groups() -> None:
    config = cast(
        "Configuration",
        {"docker": {"images": [{"name": "camptocamp/example", "group": "other"}]}},
    )
    assert required_features(config, "default", "camptocamp", "example")["packages"] == {}
    assert required_features(config, "other", "camptocamp", "example")["packages"] != {}


def test_required_features_docker_hub_only() -> None:
    config = cast(
        "Configuration",
        {
            "docker": {
                "images": [{"name": "camptocamp/example"}],
                "repository": {"dockerhub": {}},
            },
        },
    )
    requirements = required_features(config, "default", "camptocamp", "example")
    assert requirements["packages"] == {}


def test_required_features_helm(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "chart").mkdir()
    (tmp_path / "chart" / "Chart.yaml").write_text("name: my-chart\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    config = cast("Configuration", {"helm": {"packages": [{"folder": "chart"}]}})
    requirements = required_features(config, "default", "camptocamp", "example")
    assert requirements["contents"] == [
        "the Helm charts publishing on the GitHub releases and the index branch",
    ]
    assert requirements["packages"] == {
        "camptocamp/example/my-chart": "the Helm chart 'my-chart' pushed on ghcr.io",
    }
    assert requirements["id_token"] == ["the Helm chart keyless signature"]

    config = cast("Configuration", {"helm": {"packages": [{"folder": "chart"}], "types": ["oci"]}})
    requirements = required_features(config, "default", "camptocamp", "example")
    assert requirements["contents"] == []

    config = cast(
        "Configuration",
        {"helm": {"packages": [{"folder": "chart"}], "oci": {"sign": False}}},
    )
    requirements = required_features(config, "default", "camptocamp", "example")
    assert requirements["id_token"] == []


def test_required_features_node_and_dispatch() -> None:
    config = cast("Configuration", {"node": {"packages": [{}]}, "dispatch": [{}]})
    requirements = required_features(config, "default", "camptocamp", "example")
    assert requirements["contents"] == ["the repository dispatch events"]
    assert len(requirements["unprobed_packages"]) == 1
    assert requirements["id_token"] == ["the npm package provenance"]


def _fake_request(routes: dict[str, Any]):
    def request(
        url: str,
        headers: dict[str, str] | None = None,
        data: dict[str, Any] | None = None,
        method: str | None = None,
    ) -> tuple[int, Any] | None:
        for prefix, result in routes.items():
            if url.startswith(prefix):
                return result
        raise AssertionError(f"unexpected request to {url}")

    return request


def test_probe_packages_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setattr(
        tag_publish.permissions,
        "_request",
        _fake_request(
            {
                "https://ghcr.io/token": (200, {"token": "registry-token"}),
                "https://ghcr.io/v2/": (200, {"actions": ["pull", "push", "delete"], "packages": []}),
            },
        ),
    )
    assert probe_packages("camptocamp/example")[0] == "ok"


def test_probe_packages_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setattr(
        tag_publish.permissions,
        "_request",
        _fake_request(
            {
                "https://ghcr.io/token": (200, {"token": "registry-token"}),
                "https://ghcr.io/v2/": (200, {"actions": ["pull"], "packages": ["read"]}),
            },
        ),
    )
    status, message = probe_packages("camptocamp/example")
    assert status == "missing"
    assert "packages: write" in message


def test_probe_packages_unknown_when_not_created(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setattr(
        tag_publish.permissions,
        "_request",
        _fake_request(
            {
                "https://ghcr.io/token": (200, {"token": "registry-token"}),
                "https://ghcr.io/v2/": (404, None),
            },
        ),
    )
    status, message = probe_packages("camptocamp/example")
    assert status == "unknown"
    assert "probably not created yet" in message


class _Failed(githubkit.exception.RequestFailed):
    """Stand in for a githubkit.RequestFailed with the minimal attributes used by the probe."""

    def __init__(self, status_code: int) -> None:
        self.response = SimpleNamespace(status_code=status_code)


class _Github:
    def __init__(self, dispatch_error: Exception | None = None) -> None:
        self.owner = "camptocamp"
        self.repository = "example"

        def create_dispatch_event(**kwargs: object) -> None:
            if dispatch_error is not None:
                raise dispatch_error

        self.github = SimpleNamespace(
            rest=SimpleNamespace(repos=SimpleNamespace(create_dispatch_event=create_dispatch_event))
        )


def test_probe_contents_ok() -> None:
    assert tag_publish.permissions.probe_contents(cast("tag_publish.GH", _Github()))[0] == "ok"


def test_probe_contents_missing() -> None:
    status, message = tag_publish.permissions.probe_contents(
        cast("tag_publish.GH", _Github(_Failed(403))),
    )
    assert status == "missing"
    assert "contents: write" in message


def test_probe_contents_unknown() -> None:
    status, _message = tag_publish.permissions.probe_contents(cast("tag_publish.GH", _Github(_Failed(500))))
    assert status == "unknown"


def _configure_check(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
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
    _configure_check(monkeypatch, capsys)
    assert check(_config(), "default", cast("tag_publish.GH", _Github()), "pull_request")
    out = capsys.readouterr().out
    assert "::notice::The permissions required by the publishing are available" in out
    assert "id-token: write, packages: write" in out


def test_check_oidc_missing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _configure_check(monkeypatch, capsys)
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    assert not check(_config(), "default", cast("tag_publish.GH", _Github()), "pull_request")
    out = capsys.readouterr().out
    assert "::error::The ambient OIDC identity is not available" in out


def test_check_packages_missing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _configure_check(monkeypatch, capsys)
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
    assert not check(_config(), "default", cast("tag_publish.GH", _Github()), "pull_request")
    out = capsys.readouterr().out
    assert "add the permission `packages: write`" in out


def test_check_inconclusive_does_not_block(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _configure_check(monkeypatch, capsys)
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
    assert check(_config(), "default", cast("tag_publish.GH", _Github()), "pull_request")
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

    def unexpected_request(*args: object, **kwargs: object) -> None:
        raise AssertionError("no probe should be done on a fork pull request")

    monkeypatch.setattr(tag_publish.permissions, "_request", unexpected_request)
    assert check(_config(), "default", cast("tag_publish.GH", _Github()), "pull_request")
    assert "cannot be checked on a pull request coming from a fork" in capsys.readouterr().out


def test_is_fork_pull_request_same_repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    event_file = tmp_path / "event.json"
    event_file.write_text(
        json.dumps({"pull_request": {"head": {"repo": {"full_name": "camptocamp/example"}}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    monkeypatch.setenv("GITHUB_REPOSITORY", "camptocamp/example")
    assert not is_fork_pull_request()


def test_check_nothing_required(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    assert check(cast("Configuration", {}), "default", cast("tag_publish.GH", _Github()), "pull_request")
    assert "skipping the check" in capsys.readouterr().out


class _GithubStub:
    """Stand in for the `GH` class in the main integration test."""

    def __init__(self) -> None:
        self.owner = "camptocamp"
        self.repository = "example"
        self.default_branch = "master"
        self.github: Any = None


def _check_fails(*_args: object) -> bool:
    return False


def _check_passes(*_args: object) -> bool:
    return True


def _dispatch_only_config() -> "Configuration":
    # Nothing published on a pull request with the defaults, then the main() run only reaches
    # the dispatch event, no build tool is required.
    return cast("Configuration", {"dispatch": [{}]})


def test_main_exits_when_a_permission_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tag_publish, "GH", _GithubStub)
    monkeypatch.setattr(tag_publish, "get_security_md", lambda *_args: object())
    monkeypatch.setattr(tag_publish, "get_config", _dispatch_only_config)
    monkeypatch.setattr(tag_publish.permissions, "check", _check_fails)
    monkeypatch.setenv("GITHUB_REF", "refs/pull/1/merge")
    monkeypatch.setattr("sys.argv", ["tag-publish"])

    with pytest.raises(SystemExit) as error:
        main()

    assert error.value.code == 1


def test_main_continues_when_the_permissions_are_available(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tag_publish, "get_security_md", lambda *_args: object())
    monkeypatch.setattr(tag_publish, "get_config", _dispatch_only_config)
    monkeypatch.setattr(tag_publish.permissions, "check", _check_passes)
    monkeypatch.setattr(tag_publish, "require_oidc_identity", _check_passes)
    monkeypatch.setenv("GITHUB_REF", "refs/pull/1/merge")
    monkeypatch.setattr("sys.argv", ["tag-publish"])

    # The pull_request version type publishes nothing with the default configuration,
    # the run reaches the dispatch event and needs a GitHub client.
    monkeypatch.setattr(
        tag_publish.permissions,
        "_request",
        _fake_request({}),
    )

    events: list[dict[str, object]] = []
    github = _GithubStub()
    github.github = SimpleNamespace(
        rest=SimpleNamespace(
            repos=SimpleNamespace(create_dispatch_event=lambda **kwargs: events.append(kwargs))
        ),
    )
    monkeypatch.setattr(tag_publish, "GH", lambda: github)

    main()

    assert len(events) == 1
