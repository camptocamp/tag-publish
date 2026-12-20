# Copyright (c) 2024-2026 Camptocamp.  All rights reserved.

"""Tag Publish main module."""

import base64
import importlib.util
import json
import os
import pkgutil
import re
import subprocess  # nosec
import sys
from pathlib import Path
from re import Match, Pattern
from typing import Any, TypedDict, cast

import githubkit
import githubkit_schemas.latest.models
import security_md
import yaml

import tag_publish.configuration

VersionTransform = TypedDict(
    "VersionTransform",
    {
        # The from regular expression
        "from": Pattern[str],
        # The expand regular expression: https://docs.python.org/3/library/re.html#re.Match.expand
        "to": str,
    },
    total=False,
)


def require_extra(extra: str, *module_names: str) -> None:
    """
    Check that the modules provided by an optional extra are installed.

    Exit with an installation hint if any module is missing.

    Arguments:
        extra: The name of the extra that provides the modules
        module_names: The importable module names to check

    """

    def is_missing(module_name: str) -> bool:
        try:
            return importlib.util.find_spec(module_name) is None
        except (ModuleNotFoundError, ValueError):
            # Raised when a parent package of a dotted module name is not installed.
            return True

    missing = [module_name for module_name in module_names if is_missing(module_name)]
    if missing:
        print(
            f"::error::Missing optional dependencies: {', '.join(missing)}, "
            f"install tag-publish with: pip install tag-publish[{extra}]",
        )
        sys.exit(1)


def oidc_identity_available() -> bool:
    """
    Check that the job can request the ambient OIDC identity.

    GitHub Actions only exposes the `ACTIONS_ID_TOKEN_REQUEST_TOKEN` environment variable to the jobs
    having the `id-token: write` permission, without it the trusted publishing and the keyless signing
    cannot work.

    """
    return "ACTIONS_ID_TOKEN_REQUEST_TOKEN" in os.environ


def require_oidc_identity(features: list[str]) -> bool:
    """
    Check that the ambient OIDC identity is available for the features that need it.

    Arguments:
        features: The publications of the current run that require the identity

    Returns
    -------
        False if the identity is not available

    """
    if not features or oidc_identity_available():
        return True

    print(
        f"::error::{' and '.join(features)} require the ambient OIDC identity, "
        "add the permission `id-token: write` to the publishing job, see "
        "https://docs.github.com/en/actions/deployment/security-hardening-your-deployments"
        "/about-security-hardening-with-openid-connect#adding-permissions-settings",
    )
    return False


class GH:
    """GitHub helper class."""

    def __init__(self) -> None:
        """Initialize the GitHub helper class."""
        token = (
            os.environ["GITHUB_TOKEN"]
            if "GITHUB_TOKEN" in os.environ
            else subprocess.run(
                ["gh", "auth", "token"],
                check=True,
                stdout=subprocess.PIPE,
                encoding="utf-8",
            ).stdout.strip()
        )
        self.github = githubkit.GitHub(token)

        # Get repository information
        repo_name = (
            os.environ["GITHUB_REPOSITORY"]
            if "GITHUB_REPOSITORY" in os.environ
            else subprocess.run(
                ["gh", "repo", "view", "--json", "name,owner", "--jq", '(.owner.login + "/" + .name)'],
                check=True,
                stdout=subprocess.PIPE,
                encoding="utf-8",
            ).stdout.strip()
        )

        # Split owner and repository name
        self.owner, self.repository = repo_name.split("/")

        # Get repository data and default branch
        repo = self.github.rest.repos.get(
            owner=self.owner,
            repo=self.repository,
        ).parsed_data

        self.default_branch = repo.default_branch


def get_security_md(gh: GH, local: bool) -> security_md.Security:
    """
    Get the SECURITY.md file.

    Arguments:
        gh: The GitHub helper
        local: If we should use the local file

    """
    if local:
        if Path("SECURITY.md").exists():
            print("Using the local SECURITY.md file")
            with Path("SECURITY.md").open(encoding="utf-8") as open_file:
                return security_md.Security(open_file.read())
        print("No local SECURITY.md file")
        return security_md.Security("")

    try:
        security_file = gh.github.rest.repos.get_content(
            owner=gh.owner,
            repo=gh.repository,
            path="SECURITY.md",
        ).parsed_data
        print("Using SECURITY.md file from the default branch")
        assert isinstance(security_file, githubkit_schemas.latest.models.ContentFile)
        # Decode content from base64
        content = base64.b64decode(security_file.content).decode("utf-8") if security_file.content else ""
        return security_md.Security(content)
    except githubkit.exception.RequestFailed as exception:
        if exception.response.status_code == 404:
            print("No security file in the repository")
            return security_md.Security("")
        raise


def get_config() -> tag_publish.configuration.Configuration:
    """Get the configuration, with project and auto detections."""
    config: tag_publish.configuration.Configuration = {}
    if Path(".github/publish.yaml").exists():
        with Path(".github/publish.yaml").open(encoding="utf-8") as open_file:
            config = yaml.safe_load(open_file)

        # The schema validation is optional, provided by the `validation` extra.
        if importlib.util.find_spec("jsonschema_validator") is None:
            print(
                "::warning::The 'validation' extra is not installed, "
                "the '.github/publish.yaml' schema validation is skipped",
            )
        else:
            # Imported here because it is an optional dependency provided by the `validation` extra.
            import jsonschema_validator  # noqa: PLC0415

            schema_data = pkgutil.get_data("tag_publish", "schema.json")
            assert schema_data is not None
            schema = json.loads(schema_data)
            jsonschema_validator.validate(".github/publish.yaml", cast("dict[str, Any]", config), schema)

    return config


def get_value(matched: Match[str] | None, config: VersionTransform | None, value: str) -> str:
    """
    Get the final value.

    `match`, `config` and `value` are the result of `match`.

    The `config` should have a `to` key with an expand template.

    Arguments:
        matched: The matched object to a regular expression
        config: The result of `compile`
        value: The default value on returned no match

    Return the value

    """
    return matched.expand(config["to"]) if matched is not None and config is not None else value


def compile_re(config: tag_publish.configuration.Transform) -> list[VersionTransform]:
    """
    Compile the from as a regular expression of a dictionary of the config list.

    to be used with convert and match

    Arguments:
        config: The transform config

    Return the compiled transform config.

    """
    result = []
    for conf in config:
        new_conf = cast(
            "VersionTransform",
            {"to": conf.get("to", tag_publish.configuration.TRANSFORM_TO_DEFAULT)},
        )

        from_re = conf.get("from_re", tag_publish.configuration.TRANSFORM_FROM_DEFAULT)
        if from_re[0] != "^":
            from_re = f"^{from_re}"
        if from_re[-1] != "$":
            from_re += "$"

        new_conf["from"] = re.compile(from_re)
        result.append(new_conf)
    return result


def match(
    value: str,
    config: list[VersionTransform],
) -> tuple[Match[str] | None, VersionTransform | None, str]:
    """
    Get the matched version.

    Arguments:
    ---------
    value: That we want to match with
    config: The result of `compile`

    Returns the re match object, the matched config and the value as a tuple
    On no match it returns None, value

    """
    for conf in config:
        matched = conf["from"].match(value)
        if matched is not None:
            return matched, conf, value
    return None, None, value


def download_application(application_name: str, *, extra: str = "helm") -> None:
    """
    Download the application if necessary, with the included version.

    Arguments:
        application_name: The GitHub `owner/name` of the application to download
        extra: The name of the extra providing the `applications-download` dependency

    """
    require_extra(extra, "applications_download")
    # Imported here because it is an optional dependency provided by the `helm` and
    # `docker` extras.
    import applications_download  # noqa: PLC0415

    applications = applications_download.Applications()

    versions_data = pkgutil.get_data("tag_publish", "versions.yaml")

    assert versions_data is not None
    versions = yaml.safe_load(versions_data)

    applications.install(
        application_name,
        versions[application_name],
    )


class PublishedPayload(TypedDict, total=False):
    """The payload to send to the dispatch event."""

    type: str
    image: str
    folder: str
    tag: str
    repository: str
