"""Runs the "Choose the exact version" step of the Docker image workflow against a fake registry."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "docker-image.yml"
IMAGE = "ghcr.io/owner/app"
FAKE_DOCKER = """#!/bin/bash
# Called as: docker manifest inspect <image>
if [ -n "$REGISTRY_ERROR" ]; then echo "$REGISTRY_ERROR" >&2; exit 1; fi
for published in $PUBLISHED; do
    if [ "$3" = "$IMAGE:$published" ]; then echo '{}'; exit 0; fi
done
echo "manifest unknown" >&2
exit 1
"""

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


@pytest.fixture
def choose_version(tmp_path):
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["publish"]["steps"]
    script = next(step["run"] for step in steps if step.get("id") == "version")
    docker = tmp_path / "docker"
    docker.write_text(FAKE_DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    output = tmp_path / "output"

    def run(published="", registry_error=""):
        output.write_text("")
        result = subprocess.run(
            ["bash", "-e", "-c", script],
            env={
                "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
                "GITHUB_OUTPUT": str(output),
                "IMAGE": IMAGE,
                "VERSION": "0.7.0",
                "TAGS": f"{IMAGE}:0.7.0,{IMAGE}:latest",
                "PUBLISHED": published,
                "REGISTRY_ERROR": registry_error,
            },
            capture_output=True,
            text=True,
        )
        return result, dict(line.split("=", 1) for line in output.read_text().splitlines())

    return run


@pytest.mark.parametrize(
    "published, exact",
    [
        ("", "0.7.0"),
        ("0.6.0 latest", "0.7.0"),
        ("0.7.0", "0.7.0.1"),
        ("0.7.0 0.7.0.1", "0.7.0.2"),
        ("0.7.0 " + " ".join(f"0.7.0.{n}" for n in range(1, 10)), "0.7.0.10"),
    ],
)
def test_every_rebuild_gets_its_own_version(choose_version, published, exact):
    result, outputs = choose_version(published)
    assert result.returncode == 0, result.stderr
    tags = [f"{IMAGE}:0.7.0", f"{IMAGE}:latest"]
    if exact != "0.7.0":
        tags.append(f"{IMAGE}:{exact}")
    assert outputs == {"exact": exact, "tags": ",".join(tags)}


@pytest.mark.parametrize(
    "registry_error",
    [
        "received unexpected HTTP status: 503",
        "errors:\ndenied: requested access to the resource is denied",
    ],
)
def test_registry_problems_stop_the_publish(choose_version, registry_error):
    """Guessing would overwrite a published version, and add-on users would never see the update."""
    result, outputs = choose_version(published="0.7.0", registry_error=registry_error)
    assert result.returncode == 1
    assert outputs == {}


def test_publish_sets_oci_and_home_assistant_version_metadata():
    """Both Home Assistant Supervisor (io.hass.*) and multi-arch index readers need the exact version."""
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["publish"]["steps"]
    build_step = next(step for step in steps if step.get("uses", "").startswith("docker/build-push-action@"))
    labels = build_step["with"]["labels"]
    annotations = build_step["with"]["annotations"]
    assert "org.opencontainers.image.version=${{ steps.version.outputs.exact }}" in labels
    assert "io.hass.type=addon" in labels
    assert "io.hass.version=${{ steps.version.outputs.exact }}" in labels
    assert "index:org.opencontainers.image.version=${{ steps.version.outputs.exact }}" in annotations
