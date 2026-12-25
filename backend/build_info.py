"""Identifies the running build: application version, the git commit it was built from and the
installed pytoyoda version (which floats to the latest release on every container rebuild).

The commit is resolved without a git binary so it works inside the slim Docker image:
1. ``APP_GIT_SHA`` / ``APP_GIT_BRANCH`` environment variables (e.g. set via Docker build args), else
2. the ``.git`` directory copied alongside the code (``git clone`` + ``docker compose up --build``).
"""

import logging
import os
import re
from importlib import metadata
from pathlib import Path
from typing import Callable, Mapping, Optional

from .version import __version__

_LOGGER = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
SHA_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
SHORT_SHA_LENGTH = 7
PYTOYODA_PACKAGE = "pytoyoda"
CHANNEL_SOURCE = "source"  # Built from a git clone, or run without Docker.
CHANNEL_IMAGE = "image"  # Prebuilt image from the container registry (set by the Docker image workflow).
CHANNEL_ADDON = "addon"  # The same image run by Home Assistant as an add-on (set in the add-on's config.yaml).
CHANNELS = (CHANNEL_SOURCE, CHANNEL_IMAGE, CHANNEL_ADDON)


def installed_package_version(package: str) -> Optional[str]:
    """Returns the installed version of a Python distribution, or None if it is not installed."""
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        _LOGGER.warning(f"Package '{package}' is not installed; its version cannot be shown.")
        return None
    except Exception as e:
        _LOGGER.error(f"Could not read the installed version of '{package}': {e}")
        return None


def install_channel(environ: Optional[Mapping[str, str]] = None) -> str:
    """How this build was installed (APP_INSTALL_CHANNEL), which decides how it is updated and configured."""
    channel = ((os.environ if environ is None else environ).get("APP_INSTALL_CHANNEL") or "").strip().lower()
    if channel in CHANNELS:
        return channel
    if channel:
        _LOGGER.warning(f"Ignoring unknown APP_INSTALL_CHANNEL '{channel}'.")
    return CHANNEL_SOURCE


class GitMetadataReader:
    """Reads HEAD's commit and branch straight from a repository's .git files."""

    def __init__(self, repo_root: Path):
        self.repo_root = Path(repo_root)

    def _git_dir(self) -> Optional[Path]:
        dot_git = self.repo_root / ".git"
        if dot_git.is_dir():
            return dot_git
        if dot_git.is_file():
            # Worktrees and submodules use a ".git" file containing "gitdir: <path>".
            content = dot_git.read_text(encoding="utf-8").strip()
            if content.startswith("gitdir:"):
                target = Path(content[len("gitdir:"):].strip())
                return target if target.is_absolute() else (self.repo_root / target).resolve()
        return None

    @staticmethod
    def _common_dir(git_dir: Path) -> Path:
        """Linked worktrees keep shared refs in the directory named by their 'commondir' file."""
        commondir_file = git_dir / "commondir"
        if commondir_file.is_file():
            target = Path(commondir_file.read_text(encoding="utf-8").strip())
            return target if target.is_absolute() else (git_dir / target).resolve()
        return git_dir

    @staticmethod
    def _valid_sha(value: str) -> Optional[str]:
        value = value.strip().lower()
        return value if SHA_PATTERN.match(value) else None

    def _resolve_ref(self, git_dir: Path, ref: str) -> Optional[str]:
        for base in dict.fromkeys((git_dir, self._common_dir(git_dir))):
            loose_ref = base / ref
            if loose_ref.is_file():
                sha = self._valid_sha(loose_ref.read_text(encoding="utf-8"))
                if sha:
                    return sha
            packed_refs = base / "packed-refs"
            if packed_refs.is_file():
                for line in packed_refs.read_text(encoding="utf-8").splitlines():
                    if line.startswith(("#", "^")) or " " not in line:
                        continue
                    sha, name = line.split(" ", 1)
                    if name.strip() == ref:
                        return self._valid_sha(sha)
        return None

    def read(self) -> dict:
        """Returns {'commit': sha|None, 'branch': name|None}; never raises."""
        metadata = {"commit": None, "branch": None}
        try:
            git_dir = self._git_dir()
            if git_dir is None:
                return metadata
            head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
            if head.startswith("ref:"):
                ref = head[len("ref:"):].strip()
                if ref.startswith("refs/heads/"):
                    metadata["branch"] = ref[len("refs/heads/"):]
                metadata["commit"] = self._resolve_ref(git_dir, ref)
            else:
                metadata["commit"] = self._valid_sha(head)  # Detached HEAD.
        except Exception as e:
            _LOGGER.warning(f"Could not read git metadata from {self.repo_root}: {e}")
        return metadata


class BuildInfoProvider:
    """Resolves (and caches) the running build's version, commit and branch."""

    def __init__(
        self,
        repo_root: Path = REPO_ROOT,
        environ: Optional[Mapping[str, str]] = None,
        package_version: Callable[[str], Optional[str]] = installed_package_version,
    ):
        self.repo_root = Path(repo_root)
        self.environ = os.environ if environ is None else environ
        self.package_version = package_version
        self._cached: Optional[dict] = None

    def _resolve(self) -> dict:
        env_sha = GitMetadataReader._valid_sha(self.environ.get("APP_GIT_SHA", "") or "")
        env_branch = (self.environ.get("APP_GIT_BRANCH", "") or "").strip() or None
        if env_sha:
            commit, branch, source = env_sha, env_branch, "env"
        else:
            git_meta = GitMetadataReader(self.repo_root).read()
            commit, branch = git_meta["commit"], env_branch or git_meta["branch"]
            source = "git" if commit else None

        if not commit:
            _LOGGER.info("No git commit found for this build; the update check will compare release versions only.")
        return {
            "version": __version__,
            "commit": commit,
            "short_commit": commit[:SHORT_SHA_LENGTH] if commit else None,
            "branch": branch,
            "source": source,
            "channel": install_channel(self.environ),
            # Read once: an upgrade only takes effect after a restart, so this is the version in use.
            "pytoyoda_version": self.package_version(PYTOYODA_PACKAGE),
        }

    def get(self) -> dict:
        """Returns a copy of the build info; resolved once since running code cannot change it."""
        if self._cached is None:
            self._cached = self._resolve()
        return dict(self._cached)
