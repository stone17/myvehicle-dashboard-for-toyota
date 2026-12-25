"""Periodically checks GitHub for a newer version of the dashboard, and PyPI for a newer pytoyoda.

Three independent signals are gathered on every check:
* commits: the running build's git commit is compared with the head of the configured branch
  (works without any releases being published),
* releases: the latest GitHub release (falling back to the highest version tag) is compared
  with ``__version__`` (works for installs without git metadata), and
* pytoyoda: the latest release on PyPI is compared with the installed pytoyoda. pytoyoda is not
  pinned because Toyota changes its API often, so a newer release usually means a rebuild is due.

Prebuilt images are only published for releases, so image installs are never notified about commits.

Only public repository and package data is requested; nothing about the user or vehicle is sent.
"""

import asyncio
import datetime
import json
import logging
import re
import threading
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote, urlencode

import httpx

from . import config as config_module
from .build_info import CHANNEL_ADDON, CHANNEL_IMAGE, PYTOYODA_PACKAGE, SHORT_SHA_LENGTH, BuildInfoProvider
from .config import config_manager
from .version import __version__, is_newer_version, is_prerelease, parse_version

_LOGGER = logging.getLogger(__name__)

GITHUB_API_URL = "https://api.github.com"
GITHUB_WEB_URL = "https://github.com"
PYPI_API_URL = "https://pypi.org/pypi"
PYPI_PROJECT_URL = "https://pypi.org/project"
STATE_FILENAME = "update_check.json"
REQUEST_TIMEOUT_SECONDS = 10.0
MIN_INTERVAL_HOURS = 1.0
MAX_INTERVAL_HOURS = 24.0 * 30
ERROR_RETRY_HOURS = 1.0
NOTIFY_MODES = ("commits", "releases")
MAX_COMMIT_MESSAGE_LENGTH = 200

DEFAULT_SETTINGS = {
    "enabled": True,
    "interval_hours": 24,
    "repository": "stone17/myvehicle-dashboard-for-toyota",
    "branch": "main",
    "notify_on": "commits",
    "dismissed": "",
}
# Settings whose change requires a fresh GitHub request (notify_on/dismissed are evaluated locally).
NETWORK_SETTING_KEYS = ("enabled", "interval_hours", "repository", "branch")

REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9._/-]+$")

# Comparison states where the local build lacks commits that exist on GitHub.
BEHIND_STATES = ("behind", "diverged")
# Comparison states where the local build already contains the branch head.
CURRENT_STATES = ("identical", "ahead")


class UpdateSourceError(Exception):
    """Raised for failures of an update source (GitHub, PyPI) that should be surfaced to the user."""


class GitHubApiError(UpdateSourceError):
    """Raised for GitHub API failures that should be surfaced to the user."""


class PyPIError(UpdateSourceError):
    """Raised for PyPI failures that should be surfaced to the user."""


class GitHubClient:
    """Minimal GitHub REST client using conditional requests (ETag) to spare the rate limit.

    Responses answered with 304 Not Modified do not count against GitHub's limit of
    60 unauthenticated requests per hour, so the extracted data is cached per URL.
    """

    HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def __init__(self, http_client: httpx.AsyncClient, etag_cache: dict):
        self.http = http_client
        self.etag_cache = etag_cache
        self.used_cache_keys: set = set()

    @staticmethod
    def _error_detail(response: httpx.Response) -> str:
        try:
            return str(response.json().get("message") or response.reason_phrase)
        except Exception:
            return response.reason_phrase or "unknown error"

    @staticmethod
    def _rate_limit_message(response: httpx.Response) -> str:
        reset = response.headers.get("x-ratelimit-reset", "")
        try:
            reset_at = datetime.datetime.fromtimestamp(int(reset), tz=datetime.timezone.utc)
            return f"GitHub API rate limit reached; it resets at {reset_at:%H:%M} UTC."
        except (TypeError, ValueError):
            return "GitHub API rate limit reached; try again later."

    async def get(
        self,
        path: str,
        extract: Callable,
        params: Optional[dict] = None,
        none_statuses: tuple = (404,),
    ):
        """Returns extract(json) on success, the cached value on 304, or None for 'none_statuses'."""
        url = f"{GITHUB_API_URL}{path}"
        cache_key = f"{url}?{urlencode(sorted(params.items()))}" if params else url
        self.used_cache_keys.add(cache_key)
        cached = self.etag_cache.get(cache_key)
        headers = dict(self.HEADERS)
        if cached and cached.get("etag"):
            headers["If-None-Match"] = cached["etag"]

        try:
            response = await self.http.get(url, params=params, headers=headers)
        except httpx.HTTPError as e:
            raise GitHubApiError(f"Could not reach GitHub ({type(e).__name__}): {e}") from e

        if response.status_code == 304 and cached:
            return cached.get("data")
        if response.status_code in none_statuses:
            return None
        if response.status_code in (403, 429) and response.headers.get("x-ratelimit-remaining") == "0":
            raise GitHubApiError(self._rate_limit_message(response))
        if response.status_code >= 400:
            raise GitHubApiError(
                f"GitHub API returned HTTP {response.status_code} for {path}: {self._error_detail(response)}"
            )

        try:
            data = extract(response.json())
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
            raise GitHubApiError(f"Unexpected GitHub API response for {path}: {e}") from e

        etag = response.headers.get("etag")
        if etag:
            self.etag_cache[cache_key] = {"etag": etag, "data": data}
        return data


class PyPIClient:
    """Reads the latest final release of a package from PyPI's JSON API."""

    def __init__(self, http_client: httpx.AsyncClient):
        self.http = http_client

    @staticmethod
    def _parse(package: str, data: dict) -> Optional[dict]:
        version = str(data["info"]["version"]).strip()
        if parse_version(version) is None or is_prerelease(version):
            return None
        return {"version": version, "url": f"{PYPI_PROJECT_URL}/{quote(package, safe='')}/{quote(version, safe='')}/"}

    async def latest_release(self, package: str) -> Optional[dict]:
        """Returns {'version', 'url'} of the newest final release, or None if PyPI only lists pre-releases."""
        url = f"{PYPI_API_URL}/{quote(package, safe='')}/json"
        try:
            response = await self.http.get(url, headers={"Accept": "application/json"})
        except httpx.HTTPError as e:
            raise PyPIError(f"Could not reach PyPI ({type(e).__name__}): {e}") from e
        if response.status_code == 404:
            raise PyPIError(f"Package '{package}' was not found on PyPI.")
        if response.status_code >= 400:
            raise PyPIError(f"PyPI returned HTTP {response.status_code} for {package}: {response.reason_phrase}")
        try:
            return self._parse(package, response.json())
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise PyPIError(f"Unexpected PyPI response for {package}: {e}") from e


class GitHubResponseParser:
    """Converts raw GitHub API payloads into the compact dicts stored by the update checker."""

    @staticmethod
    def commit(data: dict) -> dict:
        sha = str(data["sha"]).lower()
        commit = data.get("commit") or {}
        message = str(commit.get("message") or "").strip().splitlines()
        committer = commit.get("committer") or commit.get("author") or {}
        return {
            "sha": sha,
            "short_sha": sha[:SHORT_SHA_LENGTH],
            "message": (message[0] if message else "")[:MAX_COMMIT_MESSAGE_LENGTH],
            "date": committer.get("date"),
            "url": data.get("html_url"),
        }

    @staticmethod
    def local_comparison(data: dict) -> dict:
        """Converts GitHub's compare of 'local...remote' into the local build's point of view.

        GitHub describes the *head* (remote) relative to the *base* (local): "ahead" with
        ahead_by=N means the remote has N commits the local build lacks, i.e. the build is behind.
        """
        github_status = str(data["status"])
        return {
            "status": {"ahead": "behind", "behind": "ahead"}.get(github_status, github_status),
            "ahead_by": int(data.get("behind_by") or 0),
            "behind_by": int(data.get("ahead_by") or 0),
            "url": data.get("html_url"),
        }

    @staticmethod
    def release(data: dict) -> Optional[dict]:
        tag = str(data["tag_name"])
        if data.get("draft") or data.get("prerelease") or parse_version(tag) is None:
            return None
        return {
            "tag": tag,
            "name": data.get("name") or tag,
            "url": data.get("html_url"),
            "published_at": data.get("published_at"),
            "source": "release",
        }

    @staticmethod
    def best_tag(data: list, repository: str) -> Optional[dict]:
        """Picks the highest final (non pre-release) version tag."""
        candidates = [
            str(item["name"]) for item in data
            if parse_version(item.get("name")) is not None and not is_prerelease(item.get("name"))
        ]
        if not candidates:
            return None
        tag = max(candidates, key=parse_version)
        return {
            "tag": tag,
            "name": tag,
            "url": f"{GITHUB_WEB_URL}/{repository}/tree/{quote(tag, safe='')}",
            "published_at": None,
            "source": "tag",
        }


class UpdateChecker:
    """Schedules GitHub update checks, persists their results and evaluates the notification state."""

    def __init__(
        self,
        build_info: Optional[BuildInfoProvider] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        state_path: Optional[Path] = None,
    ):
        self.build_info = build_info or BuildInfoProvider()
        self.transport = transport
        self._state_path_override = Path(state_path) if state_path else None
        self._state: dict = {"result": None, "etags": {}}
        self._state_loaded = False
        self._state_load_lock = threading.Lock()  # get_status() also runs in FastAPI's worker threads.
        self._checking = False
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self._task: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._wake_event: Optional[asyncio.Event] = None
        self._last_network_signature: Optional[str] = None

    # --- Settings -----------------------------------------------------------------------------

    @staticmethod
    def settings() -> dict:
        """Returns the effective update_check settings, defaults applied and values sanitized."""
        raw = config_manager.settings.get("update_check")
        merged = {**DEFAULT_SETTINGS, **(raw if isinstance(raw, dict) else {})}
        try:
            hours = float(merged["interval_hours"])
        except (TypeError, ValueError) as e:
            _LOGGER.warning(f"Invalid update_check.interval_hours '{merged['interval_hours']}', using default: {e}")
            hours = float(DEFAULT_SETTINGS["interval_hours"])
        merged["interval_hours"] = min(max(hours, MIN_INTERVAL_HOURS), MAX_INTERVAL_HOURS)
        merged["enabled"] = merged["enabled"] is True
        if merged["notify_on"] not in NOTIFY_MODES:
            merged["notify_on"] = DEFAULT_SETTINGS["notify_on"]
        merged["repository"] = str(merged["repository"] or "").strip()
        merged["branch"] = str(merged["branch"] or "").strip()
        merged["dismissed"] = str(merged["dismissed"] or "").strip()
        return merged

    def _effective_settings(self, build: dict) -> dict:
        """The saved settings, limited to what makes sense for the way this build was installed."""
        settings = self.settings()
        channel = build.get("channel")
        if channel in (CHANNEL_IMAGE, CHANNEL_ADDON):
            settings["notify_on"] = "releases"  # A commit cannot be installed until an image contains it.
        if channel == CHANNEL_ADDON:
            settings["enabled"] = False  # Home Assistant checks for updates, announces and installs them.
        return settings

    def _network_signature(self) -> str:
        settings = self.settings()
        return json.dumps({key: settings[key] for key in NETWORK_SETTING_KEYS}, sort_keys=True)

    # --- Persistence --------------------------------------------------------------------------

    @property
    def state_path(self) -> Path:
        return self._state_path_override or (config_module.DATA_DIR / STATE_FILENAME)

    def _ensure_state_loaded(self) -> None:
        if self._state_loaded:
            return
        with self._state_load_lock:
            if self._state_loaded:
                return
            try:
                if self.state_path.exists():
                    loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        self._state = {
                            "result": loaded.get("result") if isinstance(loaded.get("result"), dict) else None,
                            "etags": loaded.get("etags") if isinstance(loaded.get("etags"), dict) else {},
                        }
            except Exception as e:
                _LOGGER.warning(f"Ignoring unreadable update check state file {self.state_path}: {e}")
            finally:
                self._state_loaded = True

    def _save_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(self._state, indent=2), encoding="utf-8")
        except Exception as e:
            _LOGGER.error(f"Failed to write update check state to {self.state_path}: {e}", exc_info=True)

    def _current_result(self, settings: dict, build: dict) -> Optional[dict]:
        """Returns the stored result if it was produced for the same repository, branch and build."""
        self._ensure_state_loaded()
        result = self._state.get("result")
        if not result:
            return None
        matches = (
            result.get("repository") == settings["repository"]
            and result.get("branch") == settings["branch"]
            and result.get("local_commit") == build["commit"]
            and result.get("local_version") == build["version"]
        )
        return result if matches else None

    # --- Checking -----------------------------------------------------------------------------

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        return self._lock

    @staticmethod
    def _now() -> datetime.datetime:
        return datetime.datetime.now(datetime.timezone.utc)

    def _http_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT_SECONDS,
            transport=self.transport,
            follow_redirects=True,
            headers={"User-Agent": f"myvehicle-dashboard/{__version__}"},
        )

    @staticmethod
    async def _check_commits(github: GitHubClient, settings: dict, build: dict, result: dict) -> None:
        repo, branch = settings["repository"], settings["branch"]
        latest = await github.get(
            f"/repos/{repo}/commits/{quote(branch, safe='')}", GitHubResponseParser.commit
        )
        if latest is None:
            raise GitHubApiError(f"Branch '{branch}' was not found in repository '{repo}'.")
        result["latest_commit"] = latest

        local_commit = build["commit"]
        if not local_commit:
            return
        if latest["sha"] == local_commit:
            result["comparison"] = {"status": "identical", "ahead_by": 0, "behind_by": 0, "url": None}
            return
        comparison = await github.get(
            f"/repos/{repo}/compare/{local_commit}...{latest['sha']}",
            GitHubResponseParser.local_comparison,
            none_statuses=(404, 422),
        )
        # 404/422: the local commit does not exist on GitHub (local changes or a fork).
        result["comparison"] = comparison or {"status": "unknown_local", "ahead_by": 0, "behind_by": 0, "url": None}

    @staticmethod
    async def _check_release(github: GitHubClient, settings: dict, result: dict) -> None:
        repo = settings["repository"]
        release = await github.get(f"/repos/{repo}/releases/latest", GitHubResponseParser.release)
        if release is None:
            release = await github.get(
                f"/repos/{repo}/tags",
                lambda data: GitHubResponseParser.best_tag(data, repo),
                params={"per_page": 100},
            )
        result["latest_release"] = release

    @staticmethod
    async def _check_pytoyoda(pypi: PyPIClient, result: dict) -> None:
        result["latest_pytoyoda"] = await pypi.latest_release(PYTOYODA_PACKAGE)

    async def _perform_check(self, settings: dict, build: dict) -> dict:
        result = {
            "checked_at": self._now().isoformat(),
            "repository": settings["repository"],
            "branch": settings["branch"],
            "local_commit": build["commit"],
            "local_version": build["version"],
            "latest_commit": None,
            "comparison": None,
            "latest_release": None,
            "latest_pytoyoda": None,
            "errors": [],
        }
        # Invalid GitHub settings only skip the GitHub requests; the pytoyoda check does not use them.
        if not REPOSITORY_PATTERN.match(settings["repository"]):
            result["errors"].append(f"Invalid repository '{settings['repository']}'. Use the form 'owner/name'.")
        elif not BRANCH_PATTERN.match(settings["branch"]):
            result["errors"].append(f"Invalid branch name '{settings['branch']}'.")
        query_github = not result["errors"]

        etags = self._state.setdefault("etags", {})
        async with self._http_client() as http:
            github = GitHubClient(http, etags)
            pypi = PyPIClient(http)
            steps = [("pytoyoda", lambda: self._check_pytoyoda(pypi, result))]
            if query_github:
                steps = [
                    ("commits", lambda: self._check_commits(github, settings, build, result)),
                    ("releases", lambda: self._check_release(github, settings, result)),
                ] + steps
            for label, step in steps:
                try:
                    await step()
                except UpdateSourceError as e:
                    _LOGGER.warning(f"Update check ({label}) failed: {e}")
                    result["errors"].append(str(e))
                except Exception as e:
                    _LOGGER.error(f"Unexpected error during update check ({label}): {e}", exc_info=True)
                    result["errors"].append(f"Unexpected error while checking {label}: {e}")
        # Keep only this check's URLs so entries for superseded compare/commit URLs do not pile up.
        # Skipped GitHub requests (invalid settings) keep the cache for when the settings are fixed.
        if query_github:
            self._state["etags"] = {key: value for key, value in etags.items() if key in github.used_cache_keys}
        result["errors"] = list(dict.fromkeys(result["errors"]))
        return result

    @staticmethod
    def _carry_forward(result: dict, previous: Optional[dict]) -> dict:
        """Keeps the previous findings for signals that failed this time (e.g. a brief network outage),
        so an already detected update is not hidden until the next successful check."""
        if not previous or not result["errors"]:
            return result
        if result["latest_commit"] is None and result["comparison"] is None:
            result["latest_commit"] = previous.get("latest_commit")
            result["comparison"] = previous.get("comparison")
        if result["latest_release"] is None:
            result["latest_release"] = previous.get("latest_release")
        if result.get("latest_pytoyoda") is None:
            result["latest_pytoyoda"] = previous.get("latest_pytoyoda")
        return result

    async def check_now(self) -> dict:
        """Queries GitHub immediately, stores the result and returns the evaluated status."""
        async with self._get_lock():
            self._ensure_state_loaded()
            self._checking = True
            try:
                settings, build = self.settings(), self.build_info.get()
                previous = self._current_result(settings, build)
                result = self._carry_forward(await self._perform_check(settings, build), previous)
                self._state["result"] = result
                self._save_state()
                if result["errors"]:
                    _LOGGER.info(f"Update check finished with errors: {'; '.join(result['errors'])}")
                else:
                    _LOGGER.info("Update check completed.")
            finally:
                self._checking = False
        return self.get_status()

    # --- Evaluation ---------------------------------------------------------------------------

    @staticmethod
    def _evaluate_update(settings: dict, result: dict, release: Optional[dict], pytoyoda: dict) -> dict:
        """Decides whether an update is available, what kind it is and its dismissal key.

        A dashboard update takes precedence: rebuilding for it also installs the latest pytoyoda.
        """
        comparison = result.get("comparison")
        latest_commit = result.get("latest_commit")
        behind_by = int(comparison.get("behind_by") or 0) if comparison else 0
        is_behind = bool(comparison and comparison.get("status") in BEHIND_STATES and behind_by > 0)
        is_current = bool(comparison and comparison.get("status") in CURRENT_STATES)
        newer_release = bool(release and release.get("is_newer")) and not is_current

        if settings["notify_on"] == "commits" and is_behind and latest_commit:
            return {
                "update_available": True,
                "update_kind": "release" if newer_release else "commits",
                "update_key": latest_commit["sha"],
                "update_url": release["url"] if newer_release else comparison.get("url"),
                "behind_by": behind_by,
            }
        if newer_release:
            return {
                "update_available": True,
                "update_kind": "release",
                "update_key": release["tag"],
                "update_url": release.get("url"),
                "behind_by": behind_by,
            }
        if pytoyoda["is_newer"]:
            return {
                "update_available": True,
                "update_kind": "pytoyoda",
                "update_key": f"{PYTOYODA_PACKAGE}-{pytoyoda['latest']}",
                "update_url": pytoyoda["url"],
                "behind_by": behind_by,
            }
        return {"behind_by": behind_by}

    def get_status(self) -> dict:
        """Returns the current build, the last check's findings and the notification decision."""
        build = self.build_info.get()
        settings = self._effective_settings(build)
        result = self._current_result(settings, build)

        status = {
            "enabled": settings["enabled"],
            "notify_on": settings["notify_on"],
            "repository": settings["repository"],
            "branch": settings["branch"],
            "current": build,
            "pytoyoda": {"installed": build.get("pytoyoda_version"), "latest": None, "url": None, "is_newer": False},
            "latest_commit": None,
            "latest_release": None,
            "comparison": None,
            "last_checked": None,
            "errors": [],
            "checking": self._checking,
            "update_available": False,
            "update_kind": None,
            "update_key": None,
            "update_url": None,
            "behind_by": 0,
            "dismissed": False,
            "notify": False,
        }
        if result:
            release = result.get("latest_release")
            if release:
                release = {**release, "is_newer": is_newer_version(release.get("tag"), build["version"])}
            status.update(
                latest_commit=result.get("latest_commit"),
                latest_release=release,
                comparison=result.get("comparison"),
                last_checked=result.get("checked_at"),
                errors=list(result.get("errors") or []),
            )
            latest_pytoyoda = result.get("latest_pytoyoda")
            if latest_pytoyoda:
                # Compared live: a rebuild changes the installed version without invalidating the stored result.
                status["pytoyoda"].update(
                    latest=latest_pytoyoda.get("version"),
                    url=latest_pytoyoda.get("url"),
                    is_newer=is_newer_version(latest_pytoyoda.get("version"), status["pytoyoda"]["installed"]),
                )
            status.update(self._evaluate_update(settings, result, release, status["pytoyoda"]))

        status["dismissed"] = bool(status["update_key"]) and status["update_key"] == settings["dismissed"]
        status["notify"] = settings["enabled"] and status["update_available"] and not status["dismissed"]
        return status

    def dismiss(self) -> dict:
        """Hides the notification for the current update until a newer one appears."""
        status = self.get_status()
        if not status["update_available"]:
            raise ValueError("There is no update to dismiss.")
        if not config_manager.update_and_reload(["update_check", "dismissed"], status["update_key"]):
            raise RuntimeError("Failed to save the dismissed update to the user configuration.")
        return self.get_status()

    # --- Scheduling ---------------------------------------------------------------------------

    def seconds_until_due(self) -> Optional[float]:
        """Seconds until the next automatic check, 0 if due now, or None while disabled."""
        build = self.build_info.get()
        settings = self._effective_settings(build)
        if not settings["enabled"]:
            return None
        result = self._current_result(settings, build)
        if not result:
            return 0.0
        try:
            checked_at = datetime.datetime.fromisoformat(result["checked_at"])
        except (KeyError, TypeError, ValueError) as e:
            _LOGGER.warning(f"Stored update check has an invalid timestamp, checking again: {e}")
            return 0.0
        if checked_at.tzinfo is None:
            checked_at = checked_at.replace(tzinfo=datetime.timezone.utc)
        interval_hours = settings["interval_hours"]
        if result.get("errors"):
            interval_hours = min(interval_hours, ERROR_RETRY_HOURS)
        elapsed = (self._now() - checked_at).total_seconds()
        return max(0.0, interval_hours * 3600 - elapsed)

    async def _wait_for_wake(self, timeout: Optional[float]) -> None:
        try:
            await asyncio.wait_for(self._wake_event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass
        finally:
            self._wake_event.clear()

    async def _run_loop(self) -> None:
        while True:
            try:
                delay = self.seconds_until_due()
                if delay is not None and delay <= 0:
                    await self.check_now()
                    continue
                if delay is not None:
                    _LOGGER.debug(f"Next update check in {int(delay)} seconds.")
                await self._wait_for_wake(delay)
            except asyncio.CancelledError:
                _LOGGER.info("Update check task cancelled.")
                raise
            except Exception as e:
                _LOGGER.error(f"Error in update check loop: {e}", exc_info=True)
                await self._wait_for_wake(ERROR_RETRY_HOURS * 3600)

    def _on_config_changed(self, _settings: dict) -> None:
        """Wakes the scheduler when settings affecting GitHub requests change (may run in a worker thread)."""
        signature = self._network_signature()
        if signature == self._last_network_signature:
            return
        self._last_network_signature = signature
        if self._loop and self._wake_event and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._wake_event.set)

    def start(self) -> None:
        """Starts the background check loop and listens for configuration changes."""
        self._loop = asyncio.get_running_loop()
        self._wake_event = asyncio.Event()
        self._last_network_signature = self._network_signature()
        config_manager.register_listener(self._on_config_changed)
        build = self.build_info.get()
        _LOGGER.info(
            f"Running version {build['version']}"
            + (f" (commit {build['short_commit']} from {build['source']})" if build["commit"] else " (no git commit found)")
        )
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        """Stops the background check loop and unregisters the configuration listener."""
        config_manager.unregister_listener(self._on_config_changed)
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None


update_checker = UpdateChecker()
