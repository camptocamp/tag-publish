"""
Automatically generated file from a JSON schema.
"""


from typing import Any, Literal, TypedDict


class Configuration(TypedDict, total=False):
    r"""
    Tag publish configuration.

    Tag Publish configuration file (.github/publish.yaml)
    """

    transformers: "Transformers"
    r"""
    Transformers.

    The version transform configurations.

    default:
      pull_request_to_version:
      - to: pr-\1
    """

    docker: "Docker"
    r"""
    Docker.

    The configuration used to publish on Docker
    """

    pypi: "Pypi"
    r"""
    pypi.

    Configuration to publish on pypi
    """

    node: "Node"
    r"""
    node.

    Configuration to publish on node
    """

    helm: "Helm"
    r"""
    helm.

    Configuration to publish Helm charts on GitHub release and OCI registry
    """

    dispatch: list["DispatchConfig"]
    r"""
    Dispatch.

    default:
      []
    """



DISPATCH_CONFIG_DEFAULT: dict[str, Any] = {}
r""" Default value of the field path 'Dispatch item' """



DISPATCH_DEFAULT: list[Any] = []
r""" Default value of the field path 'Tag publish configuration dispatch' """



DISPATCH_EVENT_TYPE_DEFAULT = 'published'
r""" Default value of the field path 'dispatch config event_type' """



DISPATCH_REPOSITORY_DEFAULT = 'camptocamp/argocd-gs-gmf-apps'
r""" Default value of the field path 'dispatch config repository' """



DOCKER_AUTO_LOGIN_DEFAULT = True
r""" Default value of the field path 'Docker github_oidc_login' """



DOCKER_IMAGE_GROUP_DEFAULT = 'default'
r""" Default value of the field path 'Docker image group' """



DOCKER_IMAGE_SBOM_DEFAULT = True
r""" Default value of the field path 'Docker image sbom' """



DOCKER_IMAGE_TAGS_DEFAULT = ['{version}']
r""" Default value of the field path 'Docker image tags' """



DOCKER_LATEST_DEFAULT = True
r""" Default value of the field path 'Docker latest' """



DOCKER_PUSH_ATTEMPTS_DEFAULT = 3
r""" Default value of the field path 'Docker push_attempts' """



DOCKER_PUSH_RETRY_BACKOFF_DEFAULT = [10, 30]
r""" Default value of the field path 'Docker push_retry_backoff_seconds' """



DOCKER_REPOSITORY_DEFAULT = {'github': {'host': 'ghcr.io', 'versions_type': ['tag', 'default_branch', 'stabilization_branch', 'rebuild']}}
r""" Default value of the field path 'Docker repository' """



DOCKER_REPOSITORY_VERSIONS_DEFAULT = ['tag', 'default_branch', 'stabilization_branch', 'rebuild', 'feature_branch', 'pull_request']
r""" Default value of the field path 'Docker repository versions_type' """



class DispatchConfig(TypedDict, total=False):
    r"""
    dispatch config.

    Send a dispatch event to an other repository

    default:
      {}
    """

    repository: str
    r"""
    Dispatch repository.

    The repository name to be triggered

    default: camptocamp/argocd-gs-gmf-apps
    """

    event_type: str
    r"""
    Dispatch event type.

    The event type to be triggered

    default: published
    """



class Docker(TypedDict, total=False):
    r"""
    Docker.

    The configuration used to publish on Docker
    """

    latest: bool
    r"""
    Docker latest.

    Publish the latest version on tag latest

    default: True
    """

    images: list["DockerImage"]
    r""" List of images to be published """

    repository: dict[str, "DockerRepository"]
    r"""
    Docker repository.

    The repository where we should publish the images

    default:
      github:
        host: ghcr.io
        versions_type:
        - tag
        - default_branch
        - stabilization_branch
        - rebuild
    """

    github_oidc_login: bool
    r"""
    Docker auto login.

    Auto login to the GitHub Docker registry

    default: True
    """

    push_attempts: int
    r"""
    Docker push attempts.

    The number of attempts of a docker push before giving up, the push is retried on transient registry errors

    default: 3
    minimum: 1
    """

    push_retry_backoff_seconds: list["_DockerPushRetryBackoffItem"]
    r"""
    Docker push retry backoff.

    The delay in seconds applied before each retry of a docker push, the last value is repeated when there are more retries than values

    default:
      - 10
      - 30
    minItems: 1
    """



class DockerImage(TypedDict, total=False):
    r""" Docker image. """

    group: str
    r"""
    Docker image group.

    The image is in the group, should be used with the --group option of tag-publish script

    default: default
    """

    name: str
    r""" The image name """

    tags: list[str]
    r"""
    docker image tags.

    The tag name, will be formatted with the version=<the version>, the image with version=latest should be present when we call the tag-publish script

    default:
      - '{version}'
    """

    sbom: bool
    r"""
    Docker image SBOM.

    Publish the CycloneDX SBOM of the image as a keyless cosign attestation on the registry, requires the id-token: write permission on the publishing job

    default: True
    """



class DockerRepository(TypedDict, total=False):
    r""" Docker repository. """

    host: str
    r""" The host of the repository URL """

    versions_type: list[str]
    r"""
    Docker repository versions.

    The kind or version that should be published, tag, branch or value of the --version argument of the tag-publish script

    default:
      - tag
      - default_branch
      - stabilization_branch
      - rebuild
      - feature_branch
      - pull_request
    """



HELM_OCI_ENABLED_DEFAULT = True
r""" Default value of the field path 'helm OCI enabled' """



HELM_OCI_REGISTRY_DEFAULT = 'ghcr.io'
r""" Default value of the field path 'helm OCI registry' """



HELM_OCI_SIGN_DEFAULT = True
r""" Default value of the field path 'helm OCI sign' """



HELM_PACKAGE_FOLDER_DEFAULT = '.'
r""" Default value of the field path 'helm package folder' """



HELM_PACKAGE_GROUP_DEFAULT = 'default'
r""" Default value of the field path 'helm package group' """



HELM_TYPES_DEFAULT = ['oci', 'cr']
r""" Default value of the field path 'helm types' """



HELM_VERSIONS_DEFAULT = ['tag']
r""" Default value of the field path 'helm versions_type' """



class Helm(TypedDict, total=False):
    r"""
    helm.

    Configuration to publish Helm charts on GitHub release and OCI registry
    """

    packages: list["HelmPackage"]
    r""" The configuration of packages that will be published """

    versions_type: list[str]
    r"""
    helm versions.

    The kind or version that should be published, tag, branch or value of the --version argument of the tag-publish script

    default:
      - tag
    """

    types: list["_HelmTypesItem"]
    r"""
    helm types.

    The destinations the Helm charts are published to, `cr` for the GitHub Releases and their index branch, `oci` for an OCI registry

    default:
      - oci
      - cr
    """

    oci: "HelmOci"
    r"""
    helm OCI.

    The configuration for Helm chart publishing on OCI registry
    """



class HelmOci(TypedDict, total=False):
    r"""
    helm OCI.

    The configuration for Helm chart publishing on OCI registry
    """

    enabled: bool
    r"""
    helm OCI enabled.

    Enable publishing to an OCI registry, requires the workflow permission `packages: write`

    default: True
    """

    registry: str
    r"""
    helm OCI registry.

    The OCI registry host

    default: ghcr.io
    """

    sign: bool
    r"""
    helm OCI sign.

    Enable keyless signing of the chart using cosign, requires the workflow permission `id-token: write`

    default: True
    """



class HelmPackage(TypedDict, total=False):
    r"""
    helm package.

    The configuration of package that will be published
    """

    group: str
    r"""
    helm package group.

    The image is in the group, should be used with the --group option of tag-publish script

    default: default
    """

    folder: str
    r"""
    helm package folder.

    The folder of the pypi package

    default: .
    """



NODE_ARGS_DEFAULT = ['--provenance', '--access=public']
r""" Default value of the field path 'node args' """



NODE_PACKAGE_FOLDER_DEFAULT = '.'
r""" Default value of the field path 'node package folder' """



NODE_PACKAGE_GROUP_DEFAULT = 'default'
r""" Default value of the field path 'node package group' """



NODE_REPOSITORY_DEFAULT = {'github': {'host': 'npm.pkg.github.com'}}
r""" Default value of the field path 'node repository' """



NODE_VERSIONS_DEFAULT = ['tag']
r""" Default value of the field path 'node versions_type' """



class Node(TypedDict, total=False):
    r"""
    node.

    Configuration to publish on node
    """

    packages: list["NodePackage"]
    r""" The configuration of packages that will be published """

    versions_type: list[str]
    r"""
    node versions.

    The kind or version that should be published, tag, branch or value of the --version argument of the tag-publish script

    default:
      - tag
    """

    repository: dict[str, "NodeRepository"]
    r"""
    Node repository.

    The packages repository where we should publish the packages

    default:
      github:
        host: npm.pkg.github.com
    """

    args: list[str]
    r"""
    Node args.

    The arguments to pass to the publish command

    default:
      - --provenance
      - --access=public
    """



class NodePackage(TypedDict, total=False):
    r"""
    node package.

    The configuration of package that will be published
    """

    group: str
    r"""
    node package group.

    The image is in the group, should be used with the --group option of tag-publish script

    default: default
    """

    folder: str
    r"""
    node package folder.

    The folder of the node package

    default: .
    """



class NodeRepository(TypedDict, total=False):
    r""" Node repository. """

    host: str
    r""" The host of the repository URL """



PIP_PACKAGE_GROUP_DEFAULT = 'default'
r""" Default value of the field path 'pypi package group' """



PYPI_ATTESTATIONS_DEFAULT = True
r""" Default value of the field path 'pypi attestations' """



PYPI_PACKAGE_FOLDER_DEFAULT = '.'
r""" Default value of the field path 'pypi package folder' """



PYPI_VERSIONS_DEFAULT = ['tag']
r""" Default value of the field path 'pypi versions_type' """



class Pypi(TypedDict, total=False):
    r"""
    pypi.

    Configuration to publish on pypi
    """

    packages: list["PypiPackage"]
    r""" The configuration of packages that will be published """

    versions_type: list[str]
    r"""
    pypi versions.

    The kind or version that should be published, tag, branch or value of the --version argument of the tag-publish script

    default:
      - tag
    """

    attestations: bool
    r"""
    pypi attestations.

    Generate and upload the PEP 740 publish attestations to have the provenance on pypi, requires the id-token: write permission on the publishing job

    default: True
    """



class PypiPackage(TypedDict, total=False):
    r"""
    pypi package.

    The configuration of package that will be published
    """

    group: str
    r"""
    pip package group.

    The image is in the group, should be used with the --group option of tag-publish script

    default: default
    """

    folder: str
    r"""
    pypi package folder.

    The folder of the pypi package

    default: .
    """

    build_command: list[str]
    r""" The command used to do the build """



TRANSFORMERS_DEFAULT = {'pull_request_to_version': [{'to': 'pr-\\1'}]}
r""" Default value of the field path 'Tag publish configuration transformers' """



TRANSFORM_DEFAULT: list[Any] = []
r""" Default value of the field path 'transform' """



TRANSFORM_FROM_DEFAULT = '(.+)'
r""" Default value of the field path 'Version transform from_re' """



TRANSFORM_TO_DEFAULT = '\\1'
r""" Default value of the field path 'Version transform to' """



Transform = list["VersionTransform"]
r"""
transform.

A version transformer definition

default:
  []
"""



class Transformers(TypedDict, total=False):
    r"""
    Transformers.

    The version transform configurations.

    default:
      pull_request_to_version:
      - to: pr-\1
    """

    branch_to_version: "Transform"
    r"""
    transform.

    A version transformer definition

    default:
      []
    """

    tag_to_version: "Transform"
    r"""
    transform.

    A version transformer definition

    default:
      []
    """

    pull_request_to_version: "Transform"
    r"""
    transform.

    A version transformer definition

    default:
      []
    """



class VersionTransform(TypedDict, total=False):
    r""" Version transform. """

    from_re: str
    r"""
    transform from.

    The from regular expression

    default: (.+)
    """

    to: str
    r"""
    transform to.

    The expand regular expression: https://docs.python.org/3/library/re.html#re.Match.expand

    default: \1
    """



_DockerPushRetryBackoffItem = int
r""" minimum: 0 """



_HelmTypesItem = Literal['oci'] | Literal['cr']
_HELMTYPESITEM_OCI: Literal['oci'] = "oci"
r"""The values for the '_HelmTypesItem' enum"""
_HELMTYPESITEM_CR: Literal['cr'] = "cr"
r"""The values for the '_HelmTypesItem' enum"""

