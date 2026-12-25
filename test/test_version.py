import re
from pathlib import Path

import pytest

from backend.version import __version__, is_newer_version, is_prerelease, parse_version

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    "value, expected",
    [
        ("1.2.3", ((1, 2, 3, 0), 1, ())),
        ("v1.2.3", ((1, 2, 3, 0), 1, ())),
        ("V0.2", ((0, 2, 0, 0), 1, ())),
        ("1.2.3-beta.1", ((1, 2, 3, 0), 0, ((1, "beta"), (0, 1)))),
        ("1.2.3rc1", ((1, 2, 3, 0), 0, ((1, "rc"), (0, 1)))),
        ("1.2.3+build.7", ((1, 2, 3, 0), 1, ())),
        (" 2.0 ", ((2, 0, 0, 0), 1, ())),
    ],
)
def test_parse_version_valid(value, expected):
    assert parse_version(value) == expected


@pytest.mark.parametrize("value", [None, "", "latest", "release-2025", "1..2", "v", "1.2.3 beta"])
def test_parse_version_invalid(value):
    assert parse_version(value) is None


@pytest.mark.parametrize(
    "candidate, current, newer",
    [
        ("0.3.1", "0.3.0", True),
        ("v0.4", "0.3.9", True),
        ("1.0.0", "1.0.0-rc1", True),
        ("1.0.0-rc2", "1.0.0-rc1", True),
        ("1.0.0-beta10", "1.0.0-beta2", True),
        ("1.0.0-rc1", "1.0.0-beta10", True),
        ("1.0.0-beta.2", "1.0.0-beta.10", False),
        ("0.3.0", "0.3.0", False),
        ("v0.3", "0.3.0", False),
        ("0.2", "0.3.0", False),
        ("1.0.0-rc1", "1.0.0", False),
        ("garbage", "0.3.0", False),
        ("0.4.0", "garbage", False),
    ],
)
def test_is_newer_version(candidate, current, newer):
    assert is_newer_version(candidate, current) is newer


def test_is_prerelease():
    assert is_prerelease("1.0.0-beta")
    assert not is_prerelease("1.0.0")
    assert not is_prerelease("not-a-version")


def test_current_version_is_parseable_final_version():
    assert parse_version(__version__) is not None
    assert not is_prerelease(__version__)


def _workflow_version_pattern():
    """Extracts the grep -E pattern the release workflow uses to validate __version__."""
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    match = re.search(r"grep -Eq '(\^\[0-9\][^']*)'", workflow)
    assert match, "release.yml no longer contains the version validation pattern"
    return re.compile(match.group(1))


def test_release_workflow_can_read_version():
    """Regression guard: the release workflow must accept __version__ exactly as written."""
    text = (ROOT / "backend" / "version.py").read_text(encoding="utf-8")
    matches = re.findall(r'^__version__ = "([^"]+)"$', text, re.M)
    assert matches == [__version__]
    assert _workflow_version_pattern().match(__version__), (
        f"release.yml would reject __version__ = '{__version__}' (no 'v' prefix, '_' or '+build' allowed)"
    )


@pytest.mark.parametrize(
    "value, accepted",
    [
        ("0.4.0", True),
        ("1.0.0-beta1", True),
        ("0.7.0.1", False),
        ("v0.4.0", False),
        ("0.4.0+b1", False),
    ],
)
def test_release_workflow_version_rule(value, accepted):
    assert bool(_workflow_version_pattern().match(value)) is accepted


def test_release_and_docker_workflows_are_valid_and_ordered():
    """Regression guard: workflows parse cleanly, pass bash syntax checks, and publish the image before the release."""
    import shutil
    import subprocess
    import yaml

    release_wf = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
    docker_wf = yaml.safe_load((ROOT / ".github" / "workflows" / "docker-image.yml").read_text(encoding="utf-8"))

    # The GitHub release job must wait for the Docker image job so users are not notified prematurely.
    release_jobs = release_wf["jobs"]
    assert "image" in release_jobs["release"]["needs"]
    assert release_jobs["image"]["uses"] == "./.github/workflows/docker-image.yml"

    # Pull requests must only run the read-only test job, never a job with packages: write.
    docker_jobs = docker_wf["jobs"]
    assert docker_jobs["test"]["permissions"] == {"contents": "read"}
    assert docker_jobs["publish"]["permissions"].get("packages") == "write"
    assert "publish == 'true'" in docker_jobs["publish"]["if"]

    bash = shutil.which("bash")
    if bash:
        for wf_name, wf in (("release.yml", release_wf), ("docker-image.yml", docker_wf)):
            for job_name, job in wf.get("jobs", {}).items():
                for step in job.get("steps", []):
                    script = step.get("run")
                    if not script:
                        continue
                    # Replace ${{ ... }} expressions with safe placeholders before syntax checking.
                    sanitized = re.sub(r"\$\{\{[^}]+\}\}", "placeholder", script)
                    proc = subprocess.run([bash, "-n"], input=sanitized, text=True, capture_output=True)
                    assert proc.returncode == 0, f"Bash syntax error in {wf_name} ({job_name}): {proc.stderr}"
