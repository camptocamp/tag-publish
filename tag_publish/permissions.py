"""
Verify the permissions required by the publishing, dynamically.

Instead of parsing the workflow YAML files (which can't see the reusable workflows, the
organization policies or the fork pull request token downgrade), we probe the ambient credentials
by effectively using them: mint an OIDC token, ask the GitHub container registry for the permissions
of the package paths, and send an inert repository dispatch event.

A conclusive negative result (the permission is really refused) is an error, an inconclusive one
(the registry is unreachable, the package doesn't exist yet) is a warning that doesn't block the run.
"""

import base64
import json
import os
from pathlib import Path
from typing import Any, Literal, TypedDict, cast
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import githubkit.exception
import yaml

import tag_publish
import tag_publish.configuration

Status = Literal["ok", "missing", "unknown"]
r"""The outcome of a permission probe."""

PROBE_EVENT_TYPE = "tag-publish-permission-probe"
r"""The event type of the inert repository dispatch event used to probe `contents: write`."""

_TIMEOUT = 10


def _request(
    url: str,
    headers: dict[str, str] | None = None,
    data: dict[str, Any] | None = None,
    method: str | None = None,
) -> tuple[int, Any] | None:
    """
    Do an HTTP request and return the status code and the parsed JSON body.

    Return None on a network failure, the caller reports an inconclusive check.
    """
    body = json.dumps(data).encode("utf-8") if data is not None else None
    request = Request(url, data=body, method=method)  # noqa: S310
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urlopen(request, timeout=_TIMEOUT) as response:  # noqa: S310
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, None
    except (URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError):
        # Not catching the exception would abort the publication on a registry outage, the check
        # is best-effort: report it as inconclusive.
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
            "The ambient OIDC identity is not available, add the permission `id-token: write` "
            "to the publishing job, see https://docs.github.com/en/actions/deployment"
            "/security-hardening-your-deployments/about-security-hardening-with-openid-connect"
            "#adding-permissions-settings",
        )
    # The environment variable value contains a placeholder `??`, replaced the same way by the
    # official actions toolkit.
    url = f"{request_url.replace('??', '?')}&audience=sigstore"
    result = _request(url, {"Authorization": f"Bearer {request_token}"})
    if result is None:
        return "unknown", "The OIDC token endpoint cannot be reached, the check is inconclusive."
    status, payload = result
    if status == 200 and isinstance(payload, dict) and payload.get("value"):
        return "ok", "The ambient OIDC identity is available"
    if status in (400, 401, 403):
        return (
            "missing",
            f"The OIDC token request was refused with status {status}, the publishing job probably "
            "misses the permission `id-token: write` or the OIDC is disabled on the repository",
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
    result = _request(f"https://ghcr.io/token?{query}", {"Authorization": f"Basic {basic}"})
    if (
        result is None
        or result[0] != 200
        or not isinstance(result[1], dict)
        or not isinstance(result[1].get("token"), str)
    ):
        return "unknown", f"The token exchange for the package '{path}' failed, the check is inconclusive."
    permissions = _request(
        f"https://ghcr.io/v2/{path}/permissions",
        {"Authorization": f"Bearer {result[1]['token']}"},
    )
    if permissions is None:
        return "unknown", f"The registry cannot be reached, the check of '{path}' is inconclusive."
    status, payload = permissions
    if status != 200 or not isinstance(payload, dict):
        return (
            "unknown",
            f"The permissions of the package '{path}' cannot be read (status {status}), it is "
            "probably not created yet, the first push will confirm the `packages: write` permission",
        )
    actions = payload.get("actions")
    packages = payload.get("packages")
    push_actions = actions if isinstance(actions, list) else []
    push_packages = packages if isinstance(packages, list) else []
    if "push" in push_actions or "write" in push_packages:
        return "ok", f"The package '{path}' can be written"
    return (
        "missing",
        f"The token cannot push the package '{path}', add the permission `packages: write` to the "
        "publishing job",
    )


def probe_contents(github: tag_publish.GH) -> tuple[Status, str]:
    """
    Check the `contents: write` permission by sending an inert repository dispatch event.

    No workflow listens to the probe event type, the only effect is a recorded delivery.
    """
    try:
        github.github.rest.repos.create_dispatch_event(
            owner=github.owner,
            repo=github.repository,
            data={"event_type": PROBE_EVENT_TYPE, "client_payload": {"source": "tag-publish"}},
        )
    except githubkit.exception.RequestFailed as error:
        if error.response.status_code == 403:
            return (
                "missing",
                "The repository dispatch event was refused, add the permission `contents: write` "
                "to the publishing job",
            )
        return "unknown", f"The repository dispatch probe answered {error.response.status_code}."
    return "ok", "The repository dispatch event was accepted"


class Requirements(TypedDict):
    """What the publishing configuration needs, to be checked by probes."""

    id_token: list[str]
    """The publications that need the ambient OIDC identity, they need `id-token: write`."""

    contents: list[str]
    """The publications that need `contents: write`."""

    packages: dict[str, str]
    """The probed ghcr.io package paths, mapped to the publication that needs them."""

    unprobed_packages: list[str]
    """The publications that need `packages: write` on a registry we cannot probe."""


def _uses_ghcr(host: str) -> bool:
    """Check if a registry host is the GitHub container registry."""
    return host == "ghcr.io" or host.endswith(".ghcr.io")


def required_features(
    config: tag_publish.configuration.Configuration,
    group: str,
    owner: str,
    repository: str,
) -> Requirements:
    """
    List the permissions required by the publishing configuration.

    The union is done over all the version types: the publishing job needs them all to be able to
    do its work on a tag or on a branch, even if the current run publishes nothing.

    Arguments:
        config: The publishing configuration
        group: The group of packages to be published
        owner: The repository owner, used for the Helm OCI package paths
        repository: The repository name, used for the Helm OCI package paths

    """
    requirements: Requirements = {
        "id_token": [],
        "contents": [],
        "packages": {},
        "unprobed_packages": [],
    }
    configuration = tag_publish.configuration

    docker_config = config.get("docker", {})
    docker_images = [
        image
        for image in docker_config.get("images", [])
        if image.get("group", configuration.DOCKER_IMAGE_GROUP_DEFAULT) == group
    ]
    if docker_images:
        docker_repositories: dict[str, tag_publish.configuration.DockerRepository] = docker_config.get(
            "repository",
            cast(
                "dict[str, tag_publish.configuration.DockerRepository]",
                configuration.DOCKER_REPOSITORY_DEFAULT,
            ),
        )
        ghcr_repositories = [
            conf for conf in docker_repositories.values() if _uses_ghcr(conf.get("host", ""))
        ]
        if ghcr_repositories:
            for image in docker_images:
                for repository_config in ghcr_repositories:
                    image_name = image.get("name", "")
                    path = image_name.lower()
                    requirements["packages"].setdefault(
                        path,
                        f"the Docker image '{image_name}' pushed on {repository_config.get('host')}",
                    )
        if any(image.get("sbom", configuration.DOCKER_IMAGE_SBOM_DEFAULT) for image in docker_images):
            requirements["id_token"].append("the Docker image SBOM attestations")

    pypi_config = config.get("pypi", {})
    pypi_packages = [
        package
        for package in pypi_config.get("packages", [])
        if package.get("group", configuration.PIP_PACKAGE_GROUP_DEFAULT) == group
    ]
    if pypi_packages:
        requirements["id_token"].append("the PyPI OIDC login and the publish attestations")

    node_config = config.get("node", {})
    node_packages = [
        package
        for package in node_config.get("packages", [])
        if package.get("group", configuration.NODE_PACKAGE_GROUP_DEFAULT) == group
    ]
    if node_packages:
        node_repositories: dict[str, tag_publish.configuration.NodeRepository] = node_config.get(
            "repository",
            cast(
                "dict[str, tag_publish.configuration.NodeRepository]",
                configuration.NODE_REPOSITORY_DEFAULT,
            ),
        )
        hosts = {str(conf.get("host", "")) for conf in node_repositories.values()}
        if "npm.pkg.github.com" in hosts:
            requirements["unprobed_packages"].append(
                "the npm packages pushed on npm.pkg.github.com need the permission `packages: write` "
                "on the publishing job, it cannot be checked dynamically"
            )
        if "--provenance" in node_config.get("args", configuration.NODE_ARGS_DEFAULT):
            requirements["id_token"].append("the npm package provenance")

    helm_config = config.get("helm", {})
    helm_packages = [
        package
        for package in helm_config.get("packages", [])
        if package.get("group", configuration.HELM_PACKAGE_GROUP_DEFAULT) == group
    ]
    if helm_packages:
        helm_types = helm_config.get("types", configuration.HELM_TYPES_DEFAULT)
        if "cr" in helm_types:
            requirements["contents"].append(
                "the Helm charts publishing on the GitHub releases and the index branch"
            )
        if "oci" in helm_types:
            helm_oci_config = helm_config.get("oci") or {}
            if helm_oci_config.get("enabled", configuration.HELM_OCI_ENABLED_DEFAULT):
                registry = helm_oci_config.get("registry", configuration.HELM_OCI_REGISTRY_DEFAULT)
                if _uses_ghcr(registry):
                    for package in helm_packages:
                        chart_name = _chart_name(
                            package.get("folder", configuration.HELM_PACKAGE_FOLDER_DEFAULT)
                        )
                        path = f"{owner}/{repository}/{chart_name}".lower()
                        requirements["packages"].setdefault(
                            path, f"the Helm chart '{chart_name}' pushed on {registry}"
                        )
                else:
                    requirements["unprobed_packages"].append(
                        f"the Helm charts pushed on the {registry} OCI registry need the write permission "
                        "on that registry, it cannot be checked dynamically"
                    )
            if helm_oci_config.get("sign", configuration.HELM_OCI_SIGN_DEFAULT):
                requirements["id_token"].append("the Helm chart keyless signature")

    if config.get("dispatch", []):
        requirements["contents"].append("the repository dispatch events")

    return requirements


def _chart_name(folder: str) -> str:
    """
    Get the name of the Helm chart of a folder, empty on a unreadable Chart.yaml.

    """
    chart_path = Path(folder) / "Chart.yaml"
    try:
        with chart_path.open(encoding="utf-8") as chart_file:
            chart = yaml.safe_load(chart_file)
    except OSError:
        # The folder is not checked out or the chart file is malformed, the chart publishing will
        # fail later with a much better error message.
        return ""
    return str(chart.get("name", "")) if isinstance(chart, dict) else ""


def is_fork_pull_request() -> bool:
    """
    Check that the current run is a pull request coming from a forked repository.

    GitHub downgrades the `GITHUB_TOKEN` to read-only on these runs, whatever the permissions
    declared in the workflow, then a dynamic probe would always report a false missing permission.
    """
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    repository = os.environ.get("GITHUB_REPOSITORY")
    if not event_path or not repository:
        return False
    try:
        with Path(event_path).open(encoding="utf-8") as event_file:
            event = json.load(event_file)
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(event, dict):
        return False
    pull_request = event.get("pull_request")
    if not isinstance(pull_request, dict):
        return False
    head = pull_request.get("head")
    if not isinstance(head, dict):
        return False
    head_repository = head.get("repo")
    if not isinstance(head_repository, dict):
        return False
    full_name = head_repository.get("full_name")
    return isinstance(full_name, str) and full_name.lower() != repository.lower()


def check(
    config: tag_publish.configuration.Configuration,
    group: str,
    github: tag_publish.GH,
    version_type: str,
) -> bool:
    """
    Verify by probing them the permissions required by the publishing configuration.

    Report the missing permissions as errors, the inconclusive results as warnings, and a notice
    summarizing the verified permissions to have them visible in the pull request checks.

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

    requirements = required_features(config, group, github.owner, github.repository)
    if not (
        requirements["id_token"]
        or requirements["contents"]
        or requirements["packages"]
        or requirements["unprobed_packages"]
    ):
        print("No publishing of this configuration requires an additional permission, skipping the check")
        return True

    print("::group::Publishing permissions check")
    print(
        "Checking by effectively using them: "
        + ", ".join(
            sorted(
                [
                    *(["id-token: write"] * bool(requirements["id_token"])),
                    *(
                        ["packages: write"]
                        * bool(requirements["packages"] or requirements["unprobed_packages"])
                    ),
                    *(["contents: write"] * bool(requirements["contents"])),
                ],
            ),
        ),
    )
    for description in requirements["id_token"]:
        print(f" - {description} requires `id-token: write`")
    for description in requirements["contents"]:
        print(f" - {description} requires `contents: write`")
    for path, description in requirements["packages"].items():
        print(f" - {description} requires `packages: write` (checked on the package '{path}')")

    findings: list[tuple[Status, str]] = []
    verified: list[str] = []

    if requirements["id_token"]:
        status, message = probe_oidc()
        findings.append((status, message))
        if status == "ok":
            verified.append("id-token: write")

    packages_status: Status | None = None
    for path in requirements["packages"]:
        status, message = probe_packages(path)
        findings.append((status, message))
        if status == "ok" and packages_status != "missing":
            packages_status = "ok"
        elif status == "missing":
            packages_status = "missing"
    if packages_status == "ok":
        verified.append("packages: write")

    if requirements["contents"]:
        status, message = probe_contents(github)
        findings.append((status, message))
        if status == "ok":
            verified.append("contents: write")

    success = True
    for status, message in findings:
        if status == "missing":
            print(f"::error::{message}")
            success = False
        elif status == "unknown":
            print(f"::warning::{message}")
    for description in requirements["unprobed_packages"]:
        if packages_status is not None:
            # The same `packages: write` permission was just verified on another registry path.
            continue
        print(f"::notice::{description}")

    if success:
        if verified:
            print(
                f"::notice::The permissions required by the publishing are available: "
                f"{', '.join(verified)} (verified by effectively using them)",
            )
    else:
        print("::error::At least one permission required by the publishing is missing")
    print("::endgroup::")
    return success
