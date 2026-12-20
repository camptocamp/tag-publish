# Copyright (c) 2024-2026 Camptocamp.  All rights reserved.

"""
Verify the permissions required by the publishing, dynamically.

Instead of parsing the workflow YAML (which can't see the reusable workflows, the organization
policies or the fork pull request token downgrade) we probe the ambient credentials by effectively
using them: mint an OIDC token, query the GitHub container registry permissions endpoint, and send
a repository dispatch request that is always rejected for its payload. A conclusively refused
permission is an error, an inconclusive result (unreachable registry, package not created yet) is
a warning that doesn't block the run.
"""

import base64
import json
import os
from pathlib import Path
from typing import Any, Literal, cast
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import githubkit.exception
import yaml

import tag_publish
import tag_publish.configuration

Status = Literal["ok", "missing", "unknown"]
r"""The outcome of a permission probe."""


def _request(
    url: str, headers: dict[str, str] | None = None, data: dict[str, Any] | None = None
) -> tuple[int, Any] | None:
    """
    Do an HTTP request and return the status code and the parsed JSON body, None on network failure.
    """
    body = json.dumps(data).encode("utf-8") if data is not None else None
    request = Request(url, data=body)  # noqa: S310
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    try:
        # Only the https URLs built in this module are requested, no user provided scheme.
        with urlopen(request, timeout=10) as response:  # noqa: S310  # nosec B310
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, None
    except (URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError):
        # Not catching would abort the publication on a registry outage, the check is best-effort.
        print(f"::warning::The request to {url} failed, the permission check is inconclusive.")
        return None


def probe_oidc() -> tuple[Status, str]:
    """
    Check the `id-token: write` permission by requesting an ambient OIDC token.
    """
    request_url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL")
    request_token = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not request_url or not request_token:
        return (
            "missing",
            (
                "The ambient OIDC identity is not available, add the permission `id-token: write` to the "
                "publishing job, see https://docs.github.com/en/actions/deployment"
                "/security-hardening-your-deployments/about-security-hardening-with-openid-connect"
            ),
        )
    # The environment variable value contains a placeholder `??`, replaced the same way by the
    # official actions toolkit.
    result = _request(
        f"{request_url.replace('??', '?')}&audience=sigstore",
        {"Authorization": f"Bearer {request_token}"},
    )
    if result is None:
        return "unknown", "The OIDC token endpoint cannot be reached, the check is inconclusive."
    status, payload = result
    if status == 200 and isinstance(payload, dict) and payload.get("value"):
        return "ok", "The ambient OIDC identity is available"
    if status in (400, 401, 403):
        return (
            "missing",
            (
                f"The OIDC token request was refused with status {status}, the publishing job probably "
                "misses the permission `id-token: write` or the OIDC is disabled on the repository"
            ),
        )
    return "unknown", f"The OIDC token endpoint answered {status}, the check is inconclusive."


def probe_packages(path: str) -> tuple[Status, str]:
    """
    Check the `packages: write` permission on a ghcr.io package path.
    """
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        return "unknown", "GITHUB_TOKEN is not set, the packages permission check is inconclusive."
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    query = urlencode({"service": "ghcr.io", "scope": f"repository:{path}:pull,push"})
    exchange = _request(f"https://ghcr.io/token?{query}", {"Authorization": f"Basic {basic}"})
    if (
        exchange is None
        or exchange[0] != 200
        or not isinstance(exchange[1], dict)
        or not isinstance(exchange[1].get("token"), str)
    ):
        return "unknown", f"The token exchange for the package '{path}' failed, the check is inconclusive."
    permissions = _request(
        f"https://ghcr.io/v2/{path}/permissions",
        {"Authorization": f"Bearer {exchange[1]['token']}"},
    )
    if permissions is None:
        return "unknown", f"The registry cannot be reached, the check of '{path}' is inconclusive."
    status, payload = permissions
    if status != 200 or not isinstance(payload, dict):
        return (
            "unknown",
            (
                f"The permissions of the package '{path}' cannot be read (status {status}), it is probably "
                "not created yet, the first push will confirm the `packages: write` permission"
            ),
        )
    actions = payload.get("actions")
    packages = payload.get("packages")
    if "push" in (actions if isinstance(actions, list) else []) or "write" in (
        packages if isinstance(packages, list) else []
    ):
        return "ok", f"The package '{path}' can be written"
    return (
        "missing",
        (
            f"The token cannot push the package '{path}', add the permission `packages: write` to the "
            "publishing job"
        ),
    )


def probe_contents(github: tag_publish.GH) -> tuple[Status, str]:
    """
    Check the `contents: write` permission with a repository dispatch request always rejected.

    The event type is deliberately missing from the payload: GitHub verifies the token permissions
    before the request parameters, then a 403 means the permission is missing and a 422 means the
    permission is there but the event was rejected, no dispatch event is delivered, then no
    workflow can be enqueued by this probe.
    """
    try:
        github.github.request("POST", f"/repos/{github.owner}/{github.repository}/dispatches", json={})
    except githubkit.exception.RequestFailed as error:
        if error.response.status_code == 403:
            return (
                "missing",
                (
                    "The repository dispatch request was refused, add the permission `contents: write` "
                    "to the publishing job"
                ),
            )
        if error.response.status_code == 422:
            return (
                "ok",
                "The repository dispatch request was rejected for its payload, the permission is available",
            )
        return "unknown", f"The repository dispatch probe answered {error.response.status_code}."
    return "unknown", "The repository dispatch probe unexpectedly succeeded, the check is inconclusive."


def _uses_ghcr(host: str) -> bool:
    """Check if a registry host is the GitHub container registry."""
    return host == "ghcr.io" or host.endswith(".ghcr.io")


def _chart_name(folder: str) -> str:
    """
    Get the name of the Helm chart of a folder, empty on a unreadable Chart.yaml.
    """
    try:
        with (Path(folder) / "Chart.yaml").open(encoding="utf-8") as chart_file:
            chart = yaml.safe_load(chart_file)
    except OSError:
        # The publishing of the chart will fail later with a much better error message.
        return ""
    return str(chart.get("name", "")) if isinstance(chart, dict) else ""


def required_features(
    config: tag_publish.configuration.Configuration,
    group: str,
    owner: str,
    repository: str,
) -> tuple[list[str], list[str], dict[str, str]]:
    """
    List what the publishing configuration needs, to be verified by the probes.

    Return the features needing `id-token: write`, the features needing `contents: write` and the
    ghcr.io package paths needing `packages: write` mapped to their description. The union is done
    over all the version types: the publishing job needs them all to do its work on a tag or on a
    branch, even if the current run publishes nothing.

    Arguments:
        config: The publishing configuration
        group: The group of packages to be published
        owner: The repository owner, used for the Helm OCI package paths
        repository: The repository name, used for the Helm OCI package paths

    """
    configuration = tag_publish.configuration
    id_token: list[str] = []
    contents: list[str] = []
    paths: dict[str, str] = {}

    docker_config = config.get("docker", {})
    images = [
        image
        for image in docker_config.get("images", [])
        if image.get("group", configuration.DOCKER_IMAGE_GROUP_DEFAULT) == group
    ]
    if images:
        docker_repositories: dict[str, tag_publish.configuration.DockerRepository] = docker_config.get(
            "repository",
            cast(
                "dict[str, tag_publish.configuration.DockerRepository]",
                configuration.DOCKER_REPOSITORY_DEFAULT,
            ),
        )
        if any(_uses_ghcr(conf.get("host", "")) for conf in docker_repositories.values()):
            for image in images:
                name = image.get("name", "")
                paths.setdefault(name.lower(), f"the Docker image '{name}'")
        if any(image.get("sbom", configuration.DOCKER_IMAGE_SBOM_DEFAULT) for image in images):
            id_token.append("the Docker image SBOM attestations")

    pypi_packages = [
        package
        for package in config.get("pypi", {}).get("packages", [])
        if package.get("group", configuration.PIP_PACKAGE_GROUP_DEFAULT) == group
    ]
    if pypi_packages:
        id_token.append("the PyPI OIDC login and the publish attestations")

    node_config = config.get("node", {})
    if any(
        package.get("group", configuration.NODE_PACKAGE_GROUP_DEFAULT) == group
        for package in node_config.get("packages", [])
    ) and "--provenance" in node_config.get("args", configuration.NODE_ARGS_DEFAULT):
        id_token.append("the npm package provenance")

    helm_config = config.get("helm", {})
    helm_packages = [
        package
        for package in helm_config.get("packages", [])
        if package.get("group", configuration.HELM_PACKAGE_GROUP_DEFAULT) == group
    ]
    if helm_packages:
        types = helm_config.get("types", configuration.HELM_TYPES_DEFAULT)
        if "cr" in types:
            contents.append("the Helm charts publishing on the GitHub releases and the index branch")
        oci_config = helm_config.get("oci") or {}
        if "oci" in types and oci_config.get("enabled", configuration.HELM_OCI_ENABLED_DEFAULT):
            if _uses_ghcr(oci_config.get("registry", configuration.HELM_OCI_REGISTRY_DEFAULT)):
                for package in helm_packages:
                    chart = _chart_name(package.get("folder", configuration.HELM_PACKAGE_FOLDER_DEFAULT))
                    if chart:
                        paths.setdefault(
                            f"{owner}/{repository}/{chart}".lower(),
                            f"the Helm chart '{chart}'",
                        )
            if oci_config.get("sign", configuration.HELM_OCI_SIGN_DEFAULT):
                id_token.append("the Helm chart keyless signature")

    if config.get("dispatch", []):
        contents.append("the repository dispatch events")

    return id_token, contents, paths


def is_fork_pull_request() -> bool:
    """
    Check that the current run is a pull request coming from a forked repository.

    GitHub downgrades the GITHUB_TOKEN to read-only on these runs, whatever the workflow
    permissions, then a probe would always report a false missing permission.
    """
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    repository = os.environ.get("GITHUB_REPOSITORY")
    if not event_path or not repository:
        return False
    try:
        with Path(event_path).open(encoding="utf-8") as event_file:
            event = json.load(event_file)
        full_name = event["pull_request"]["head"]["repo"]["full_name"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return isinstance(full_name, str) and full_name.lower() != repository.lower()


def check(
    config: tag_publish.configuration.Configuration,
    group: str,
    github: tag_publish.GH,
    version_type: str,
) -> bool:
    """
    Verify by probing them the permissions required by the publishing configuration.

    Report the conclusively missing permissions as errors, the inconclusive results as warnings, and
    a notice on success, to have the verification visible in the pull request checks.

    Arguments:
        config: The publishing configuration
        group: The group of packages to be published
        github: The GitHub helper
        version_type: The kind of release we do

    Returns
    -------
        False if a permission is conclusively missing

    """
    if version_type == "pull_request" and is_fork_pull_request():
        print(
            "::notice::The publishing permissions cannot be checked on a pull request coming from a "
            "fork, the GITHUB_TOKEN is read-only whatever the workflow permissions.",
        )
        return True

    id_token, contents, paths = required_features(config, group, github.owner, github.repository)
    if not (id_token or contents or paths):
        print("No publishing of this configuration requires an additional permission, skipping the check")
        return True

    print("::group::Publishing permissions check")
    print(
        "Checking by effectively using them the permissions required by: "
        + ", ".join([*id_token, *contents, *paths.values()]),
    )
    findings = (
        ([probe_oidc()] if id_token else [])
        + [probe_packages(path) for path in paths]
        + ([probe_contents(github)] if contents else [])
    )
    for status, message in findings:
        if status == "unknown":
            print(f"::warning::{message}")
        elif status == "missing":
            print(f"::error::{message}")
        else:
            print(message)
    success = not any(status == "missing" for status, _message in findings)
    if success:
        if all(status == "ok" for status, _message in findings):
            print(
                "::notice::All the permissions required by the publishing are available "
                "(verified by effectively using them)",
            )
    else:
        print("::error::At least one permission required by the publishing is missing")
    print("::endgroup::")
    return success
