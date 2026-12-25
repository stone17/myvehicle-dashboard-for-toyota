import asyncio
import datetime
import json

import httpx
import pytest

from backend.config import config_manager
from backend.update_checker import GITHUB_API_URL, PYPI_API_URL, UpdateChecker, update_checker
from backend.version import __version__

REPO = "owner/repo"
LOCAL_SHA = "1" * 40
REMOTE_SHA = "2" * 40
NEWER_SHA = "3" * 40
PYTOYODA_INSTALLED = "7.0.3"
PYPI_PATH = "/pypi/pytoyoda/json"


class FakeBuildInfo:
    def __init__(self, commit=LOCAL_SHA, version=__version__, branch="main", pytoyoda=PYTOYODA_INSTALLED, channel="source"):
        self.info = {
            "version": version,
            "commit": commit,
            "short_commit": commit[:7] if commit else None,
            "branch": branch,
            "source": "git" if commit else None,
            "channel": channel,
            "pytoyoda_version": pytoyoda,
        }

    def get(self):
        return dict(self.info)


class FakeGitHub:
    """Scriptable GitHub and PyPI APIs: routes map an API path to (status, json, headers).

    PyPI reports the installed pytoyoda as latest by default, so it only matters where a test says so.
    """

    def __init__(self):
        self.routes = {}
        self.requests = []
        self.pypi(PYTOYODA_INSTALLED)

    def pypi(self, version, status=200):
        self.set(PYPI_PATH, status=status, body={"info": {"version": version}})

    def set(self, path, status=200, body=None, headers=None):
        self.routes[path] = (status, body, headers or {})

    def commit(self, sha, message="Add feature\n\nDetails", path_branch="main"):
        self.set(
            f"/repos/{REPO}/commits/{path_branch}",
            body={
                "sha": sha,
                "html_url": f"https://github.com/{REPO}/commit/{sha}",
                "commit": {"message": message, "committer": {"date": "2026-12-01T10:00:00Z"}},
            },
            headers={"etag": f'"commit-{sha}"'},
        )

    def compare(self, base, head, status="ahead", ahead_by=3, behind_by=0, http_status=200):
        """Raw GitHub semantics: status/ahead_by describe 'head' (remote) relative to 'base' (local)."""
        self.set(
            f"/repos/{REPO}/compare/{base}...{head}",
            status=http_status,
            body={
                "status": status,
                "behind_by": behind_by,
                "ahead_by": ahead_by,
                "html_url": f"https://github.com/{REPO}/compare/{base}...{head}",
            },
        )

    def release(self, tag, **extra):
        self.set(
            f"/repos/{REPO}/releases/latest",
            body={
                "tag_name": tag,
                "name": f"Release {tag}",
                "html_url": f"https://github.com/{REPO}/releases/tag/{tag}",
                "published_at": "2026-12-01T10:00:00Z",
                **extra,
            },
        )

    def no_release(self, tags=()):
        self.set(f"/repos/{REPO}/releases/latest", status=404, body={"message": "Not Found"})
        self.set(f"/repos/{REPO}/tags", body=[{"name": name} for name in tags])

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.raw_path.decode().split("?")[0]
        if path not in self.routes:
            return httpx.Response(404, json={"message": "Not Found"})
        status, body, headers = self.routes[path]
        if_none_match = request.headers.get("if-none-match")
        if if_none_match and if_none_match == headers.get("etag"):
            return httpx.Response(304, headers=headers)
        return httpx.Response(status, json=body, headers=headers)

    def paths(self):
        return [r.url.raw_path.decode().split("?")[0] for r in self.requests]

    def github_requests(self):
        return [r for r in self.requests if r.url.host == "api.github.com"]


@pytest.fixture
def update_settings(monkeypatch):
    settings = {
        "enabled": True,
        "interval_hours": 24,
        "repository": REPO,
        "branch": "main",
        "notify_on": "commits",
        "dismissed": "",
    }
    monkeypatch.setitem(config_manager.settings, "update_check", settings)
    return settings


@pytest.fixture
def github():
    return FakeGitHub()


@pytest.fixture
def make_checker(tmp_path, github, update_settings):
    def factory(build=None, state_path=None):
        return UpdateChecker(
            build_info=build or FakeBuildInfo(),
            transport=httpx.MockTransport(github.handler),
            state_path=state_path or tmp_path / "update_check.json",
        )

    return factory


# --- Commit based detection ------------------------------------------------------------------


async def test_behind_branch_reports_commit_update(make_checker, github):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, status="ahead", ahead_by=3)  # Remote is 3 commits ahead.
    github.no_release(tags=["0.2"])

    status = await make_checker().check_now()

    assert status["update_available"] and status["notify"]
    assert status["update_kind"] == "commits"
    assert status["update_key"] == REMOTE_SHA
    assert status["behind_by"] == 3
    assert status["comparison"] == {
        "status": "behind",
        "ahead_by": 0,
        "behind_by": 3,
        "url": f"https://github.com/{REPO}/compare/{LOCAL_SHA}...{REMOTE_SHA}",
    }
    assert status["update_url"].endswith(f"/compare/{LOCAL_SHA}...{REMOTE_SHA}")
    assert status["latest_commit"]["message"] == "Add feature"
    assert status["latest_release"]["source"] == "tag"
    assert status["latest_release"]["is_newer"] is False
    assert status["errors"] == []


async def test_identical_commit_skips_compare_and_is_up_to_date(make_checker, github):
    github.commit(LOCAL_SHA)
    github.no_release()

    status = await make_checker().check_now()

    assert status["comparison"]["status"] == "identical"
    assert not status["update_available"]
    assert not any("/compare/" in p for p in github.paths())


async def test_local_build_ahead_of_remote_is_not_an_update(make_checker, github):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, status="behind", ahead_by=0, behind_by=2)  # Remote lags local.
    github.no_release()

    status = await make_checker().check_now()
    assert status["comparison"]["status"] == "ahead"
    assert status["comparison"]["ahead_by"] == 2
    assert not status["update_available"]


async def test_diverged_and_behind_is_an_update(make_checker, github):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, status="diverged", ahead_by=4, behind_by=1)
    github.no_release()

    status = await make_checker().check_now()
    assert status["update_available"] and status["behind_by"] == 4
    assert status["comparison"]["ahead_by"] == 1


@pytest.mark.parametrize("http_status", [404, 422])
async def test_local_commit_unknown_to_github(make_checker, github, http_status):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, http_status=http_status)
    github.no_release()

    status = await make_checker().check_now()

    assert status["comparison"]["status"] == "unknown_local"
    assert not status["update_available"]
    assert status["errors"] == []


async def test_branch_with_slash_is_url_encoded(make_checker, github, update_settings):
    update_settings["branch"] = "feature/x"
    github.commit(LOCAL_SHA, path_branch="feature%2Fx")
    github.no_release()

    status = await make_checker().check_now()
    assert status["comparison"]["status"] == "identical"


async def test_missing_branch_is_reported(make_checker, github):
    github.no_release()
    status = await make_checker().check_now()
    assert "Branch 'main' was not found" in status["errors"][0]
    assert not status["update_available"]


# --- Release based detection -----------------------------------------------------------------


async def test_newer_release_used_when_build_has_no_commit(make_checker, github):
    github.commit(REMOTE_SHA)
    github.release("v9.0.0")

    status = await make_checker(build=FakeBuildInfo(commit=None)).check_now()

    assert status["update_kind"] == "release"
    assert status["update_key"] == "v9.0.0"
    assert status["update_url"].endswith("/releases/tag/v9.0.0")
    assert status["notify"]


async def test_tag_fallback_picks_highest_final_version(make_checker, github):
    github.commit(REMOTE_SHA)
    github.no_release(tags=["0.2", "v9.1.0", "v10.0.0-beta", "nightly", "v9.0.5"])

    status = await make_checker(build=FakeBuildInfo(commit=None)).check_now()

    assert status["latest_release"]["tag"] == "v9.1.0"
    assert status["latest_release"]["url"] == f"https://github.com/{REPO}/tree/v9.1.0"
    assert status["update_key"] == "v9.1.0"


async def test_prerelease_latest_release_falls_back_to_tags(make_checker, github):
    github.commit(REMOTE_SHA)
    github.release("v9.0.0-rc1", prerelease=True)
    github.set(f"/repos/{REPO}/tags", body=[{"name": "0.1"}])

    status = await make_checker(build=FakeBuildInfo(commit=None)).check_now()
    assert status["latest_release"]["tag"] == "0.1"
    assert not status["update_available"]


async def test_release_ignored_when_build_matches_branch_head(make_checker, github):
    github.commit(LOCAL_SHA)
    github.release("v9.0.0")

    status = await make_checker().check_now()
    assert status["latest_release"]["is_newer"] is True
    assert not status["update_available"]


async def test_commits_mode_with_newer_release_keys_on_commit(make_checker, github):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, ahead_by=5)
    github.release("v9.0.0")

    status = await make_checker().check_now()

    assert status["update_kind"] == "release"
    assert status["update_key"] == REMOTE_SHA
    assert status["update_url"].endswith("/releases/tag/v9.0.0")


async def test_image_install_is_not_notified_about_commits(make_checker, github, update_settings):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, ahead_by=3)
    github.no_release()

    status = await make_checker(FakeBuildInfo(channel="image")).check_now()

    assert update_settings["notify_on"] == "commits"  # The saved setting stays untouched.
    assert status["notify_on"] == "releases"
    assert status["update_available"] is False and status["behind_by"] == 3


async def test_image_install_is_notified_about_releases_and_pytoyoda(make_checker, github):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, ahead_by=3)
    github.release("v9.0.0")
    github.pypi("7.1.0")
    checker = make_checker(FakeBuildInfo(channel="image"))

    status = await checker.check_now()
    assert (status["update_kind"], status["update_key"]) == ("release", "v9.0.0")

    github.no_release()
    assert (await checker.check_now())["update_kind"] == "pytoyoda"


async def test_addon_leaves_updates_to_home_assistant(make_checker, github, update_settings):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, ahead_by=3)
    github.release("v9.0.0")
    github.pypi("7.1.0")
    checker = make_checker(FakeBuildInfo(channel="addon"))
    assert checker.seconds_until_due() is None  # No automatic check, so no requests to GitHub or PyPI.

    # Even a stored result, e.g. from a data folder moved into the add-on, must not notify.
    status = await checker.check_now()
    assert status["update_available"] is True
    assert status["enabled"] is False and status["notify"] is False
    assert update_settings["enabled"] is True  # The saved setting stays untouched.


async def test_releases_mode_ignores_plain_commits(make_checker, github, update_settings):
    update_settings["notify_on"] = "releases"
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, ahead_by=5)
    github.no_release(tags=["0.2"])

    checker = make_checker()
    status = await checker.check_now()
    assert not status["update_available"]
    assert status["behind_by"] == 5

    github.release("v9.0.0")
    status = await checker.check_now()
    assert status["update_kind"] == "release" and status["update_key"] == "v9.0.0"


# --- Errors, caching and persistence ---------------------------------------------------------


async def test_rate_limit_is_reported_without_crashing(make_checker, github):
    reset = int(datetime.datetime(2026, 12, 18, 15, 30, tzinfo=datetime.timezone.utc).timestamp())
    limit_headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}
    github.set(f"/repos/{REPO}/commits/main", status=403, body={"message": "rate limited"}, headers=limit_headers)
    github.set(f"/repos/{REPO}/releases/latest", status=403, body={"message": "rate limited"}, headers=limit_headers)

    status = await make_checker().check_now()

    assert status["errors"] == ["GitHub API rate limit reached; it resets at 15:30 UTC."]
    assert not status["update_available"]


# --- pytoyoda (PyPI) detection ----------------------------------------------------------------


async def test_newer_pytoyoda_is_reported_when_app_is_current(make_checker, github):
    github.commit(LOCAL_SHA)
    github.no_release()
    github.pypi("7.1.0")

    status = await make_checker().check_now()

    assert status["pytoyoda"] == {
        "installed": PYTOYODA_INSTALLED,
        "latest": "7.1.0",
        "url": "https://pypi.org/project/pytoyoda/7.1.0/",
        "is_newer": True,
    }
    assert status["update_available"] and status["notify"]
    assert status["update_kind"] == "pytoyoda"
    assert status["update_key"] == "pytoyoda-7.1.0"
    assert status["update_url"] == "https://pypi.org/project/pytoyoda/7.1.0/"


async def test_current_pytoyoda_is_not_an_update(make_checker, github):
    github.commit(LOCAL_SHA)
    github.no_release()

    status = await make_checker().check_now()

    assert status["pytoyoda"]["latest"] == PYTOYODA_INSTALLED
    assert not status["pytoyoda"]["is_newer"]
    assert not status["update_available"]
    assert not status["errors"]


async def test_app_update_takes_precedence_over_pytoyoda(make_checker, github):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, ahead_by=2)
    github.no_release()
    github.pypi("7.1.0")

    status = await make_checker().check_now()

    assert status["update_kind"] == "commits" and status["update_key"] == REMOTE_SHA
    assert status["pytoyoda"]["is_newer"]


async def test_pytoyoda_prerelease_on_pypi_is_ignored(make_checker, github):
    github.commit(LOCAL_SHA)
    github.no_release()
    github.pypi("8.0.0b1")

    status = await make_checker().check_now()

    assert status["pytoyoda"]["latest"] is None
    assert not status["update_available"]


async def test_rebuilt_container_with_new_pytoyoda_clears_update(make_checker, github, tmp_path):
    github.commit(LOCAL_SHA)
    github.no_release()
    github.pypi("7.1.0")
    state_path = tmp_path / "state.json"
    assert (await make_checker(state_path=state_path).check_now())["update_kind"] == "pytoyoda"

    # Same app build, but the rebuild installed the newer pytoyoda: the stored result stays valid.
    rebuilt = make_checker(build=FakeBuildInfo(pytoyoda="7.1.0"), state_path=state_path)
    status = rebuilt.get_status()

    assert status["last_checked"] is not None
    assert status["pytoyoda"]["installed"] == "7.1.0" and not status["pytoyoda"]["is_newer"]
    assert not status["update_available"]


async def test_unknown_installed_pytoyoda_never_notifies(make_checker, github):
    github.commit(LOCAL_SHA)
    github.no_release()
    github.pypi("7.1.0")

    status = await make_checker(build=FakeBuildInfo(pytoyoda=None)).check_now()

    assert status["pytoyoda"]["installed"] is None and status["pytoyoda"]["latest"] == "7.1.0"
    assert not status["update_available"]


@pytest.mark.parametrize(
    "http_status, body, expected",
    [
        (404, {"message": "Not Found"}, "Package 'pytoyoda' was not found on PyPI."),
        (503, {}, "PyPI returned HTTP 503 for pytoyoda"),
        (200, {"unexpected": True}, "Unexpected PyPI response for pytoyoda"),
    ],
)
async def test_pypi_failures_are_reported(make_checker, github, http_status, body, expected):
    github.commit(LOCAL_SHA)
    github.no_release()
    github.set(PYPI_PATH, status=http_status, body=body)

    status = await make_checker().check_now()

    assert len(status["errors"]) == 1 and expected in status["errors"][0]
    assert status["pytoyoda"]["latest"] is None


async def test_failed_pypi_recheck_keeps_previous_pytoyoda_result(make_checker, github):
    github.commit(LOCAL_SHA)
    github.no_release()
    github.pypi("7.1.0")
    checker = make_checker()
    await checker.check_now()

    github.set(PYPI_PATH, status=502, body={})
    status = await checker.check_now()

    assert status["errors"]
    assert status["notify"] and status["update_key"] == "pytoyoda-7.1.0"


async def test_dismissed_pytoyoda_update_returns_for_newer_release(make_checker, github, update_settings):
    github.commit(LOCAL_SHA)
    github.no_release()
    github.pypi("7.1.0")
    checker = make_checker()
    await checker.check_now()
    update_settings["dismissed"] = "pytoyoda-7.1.0"
    assert checker.get_status()["dismissed"] and not checker.get_status()["notify"]

    github.pypi("7.2.0")
    status = await checker.check_now()

    assert status["notify"] and status["update_key"] == "pytoyoda-7.2.0"


async def test_github_headers_are_not_sent_to_pypi(make_checker, github):
    github.commit(LOCAL_SHA)
    github.no_release()

    await make_checker().check_now()

    pypi_request = next(r for r in github.requests if r.url.host == "pypi.org")
    github_request = github.github_requests()[0]
    assert "x-github-api-version" not in pypi_request.headers
    assert pypi_request.headers["accept"] == "application/json"
    assert pypi_request.headers["user-agent"].startswith("myvehicle-dashboard/")
    assert github_request.headers["accept"] == "application/vnd.github+json"


def test_pypi_api_url_is_https():
    assert PYPI_API_URL.startswith("https://")


async def test_network_error_is_reported(tmp_path, update_settings):
    def failing(request):
        raise httpx.ConnectError("no route to host", request=request)

    checker = UpdateChecker(
        build_info=FakeBuildInfo(), transport=httpx.MockTransport(failing), state_path=tmp_path / "s.json"
    )
    status = await checker.check_now()

    assert len(status["errors"]) == 2
    assert "Could not reach GitHub (ConnectError)" in status["errors"][0]
    assert "Could not reach PyPI (ConnectError)" in status["errors"][1]
    assert status["last_checked"] is not None


async def test_unexpected_payload_and_server_errors(make_checker, github):
    github.set(f"/repos/{REPO}/commits/main", body={"unexpected": True})
    github.set(f"/repos/{REPO}/releases/latest", status=500, body={"message": "boom"})

    status = await make_checker().check_now()

    assert any("Unexpected GitHub API response" in e for e in status["errors"])
    assert any("HTTP 500" in e and "boom" in e for e in status["errors"])


async def test_invalid_repository_makes_no_github_requests(make_checker, github, update_settings):
    update_settings["repository"] = "https://evil.example/x"
    github.pypi("99.0.0")
    status = await make_checker().check_now()
    assert status["errors"] == ["Invalid repository 'https://evil.example/x'. Use the form 'owner/name'."]
    assert github.github_requests() == []
    # The pytoyoda check does not depend on the GitHub settings.
    assert github.paths() == [PYPI_PATH]
    assert status["pytoyoda"]["is_newer"]


async def test_etag_cache_reuses_data_on_304(make_checker, github):
    github.commit(LOCAL_SHA)
    github.no_release()
    checker = make_checker()
    await checker.check_now()

    status = await checker.check_now()

    commit_requests = [r for r in github.requests if r.url.path.endswith("/commits/main")]
    assert commit_requests[-1].headers["if-none-match"] == f'"commit-{LOCAL_SHA}"'
    assert status["latest_commit"]["sha"] == LOCAL_SHA
    assert commit_requests[0].headers["user-agent"].startswith("myvehicle-dashboard/")


async def test_state_is_persisted_and_reused(make_checker, github, tmp_path):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA)
    github.no_release()
    state_path = tmp_path / "state.json"
    await make_checker(state_path=state_path).check_now()

    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["result"]["latest_commit"]["sha"] == REMOTE_SHA
    assert saved["etags"]

    restarted = make_checker(state_path=state_path)
    assert restarted.get_status()["update_available"]
    assert restarted.seconds_until_due() > 23 * 3600


async def test_stored_result_ignored_after_local_update(make_checker, github, tmp_path):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA)
    github.no_release()
    state_path = tmp_path / "state.json"
    await make_checker(state_path=state_path).check_now()

    updated = make_checker(build=FakeBuildInfo(commit=REMOTE_SHA), state_path=state_path)
    assert updated.get_status()["last_checked"] is None
    assert updated.seconds_until_due() == 0.0


async def test_failed_recheck_keeps_previously_detected_update(make_checker, github):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, ahead_by=2)
    github.no_release(tags=["0.2"])
    checker = make_checker()
    await checker.check_now()

    github.routes.clear()  # GitHub now fails for every request.
    github.set(f"/repos/{REPO}/commits/main", status=502, body={"message": "Bad Gateway"})
    github.set(f"/repos/{REPO}/releases/latest", status=502, body={"message": "Bad Gateway"})
    status = await checker.check_now()

    assert status["errors"]
    assert status["notify"] and status["update_key"] == REMOTE_SHA
    assert status["latest_release"]["tag"] == "0.2"
    assert 0 < checker.seconds_until_due() <= 3600


async def test_previous_result_not_carried_to_other_branch(make_checker, github, update_settings):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, ahead_by=2)
    github.no_release()
    checker = make_checker()
    await checker.check_now()

    update_settings["branch"] = "typo"
    status = await checker.check_now()
    assert status["latest_commit"] is None and not status["update_available"]
    assert "Branch 'typo' was not found" in status["errors"][0]


async def test_etag_cache_is_pruned_to_current_urls(make_checker, github, tmp_path):
    state_path = tmp_path / "state.json"
    github.no_release()
    checker = make_checker(state_path=state_path)
    for remote in (REMOTE_SHA, NEWER_SHA):
        github.commit(remote)
        github.compare(LOCAL_SHA, remote)
        github.set(f"/repos/{REPO}/compare/{LOCAL_SHA}...{remote}", body={
            "status": "ahead", "ahead_by": 1, "behind_by": 0, "html_url": "u"}, headers={"etag": f'"cmp-{remote}"'})
        await checker.check_now()

    etag_urls = json.loads(state_path.read_text(encoding="utf-8"))["etags"].keys()
    assert not any(REMOTE_SHA in url for url in etag_urls)
    assert any(NEWER_SHA in url for url in etag_urls)


def test_naive_timestamp_in_state_file_is_treated_as_utc(make_checker, tmp_path):
    state_path = tmp_path / "state.json"
    checked_at = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None).isoformat()
    state_path.write_text(json.dumps({"result": {
        "checked_at": checked_at, "repository": REPO, "branch": "main",
        "local_commit": LOCAL_SHA, "local_version": __version__, "errors": [],
    }}), encoding="utf-8")
    assert make_checker(state_path=state_path).seconds_until_due() > 23 * 3600


def test_corrupt_state_file_is_ignored(make_checker, tmp_path):
    state_path = tmp_path / "state.json"
    state_path.write_text("{not json", encoding="utf-8")
    checker = make_checker(state_path=state_path)
    assert checker.get_status()["last_checked"] is None


# --- Scheduling and settings -----------------------------------------------------------------


async def test_disabled_check_is_never_due_and_does_not_notify(make_checker, github, update_settings):
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA)
    github.no_release()
    checker = make_checker()
    await checker.check_now()

    update_settings["enabled"] = False
    status = checker.get_status()
    assert checker.seconds_until_due() is None
    assert status["update_available"] and not status["notify"]


async def test_failed_check_retries_within_an_hour(make_checker, github):
    status = await make_checker().check_now()
    assert status["errors"]
    assert 0 < make_checker().seconds_until_due() <= 3600


def test_settings_are_sanitized(update_settings):
    update_settings.update(interval_hours="abc", notify_on="everything", enabled="yes", branch=" dev ")
    settings = UpdateChecker.settings()
    assert settings["interval_hours"] == 24
    assert settings["notify_on"] == "commits"
    assert settings["enabled"] is False
    assert settings["branch"] == "dev"

    update_settings["interval_hours"] = 0.01
    assert UpdateChecker.settings()["interval_hours"] == 1.0


def test_defaults_apply_without_user_settings(monkeypatch):
    monkeypatch.delitem(config_manager.settings, "update_check", raising=False)
    settings = UpdateChecker.settings()
    assert settings["enabled"] is True
    assert settings["repository"] == "stone17/myvehicle-dashboard-for-toyota"


def test_shipped_default_config_enables_update_check():
    from backend.config import DEFAULT_CONFIG_PATH, ConfigManager

    defaults = ConfigManager()._read_yaml_file(DEFAULT_CONFIG_PATH, is_default=True)
    assert defaults["update_check"]["enabled"] is True
    assert defaults["update_check"]["notify_on"] == "commits"


async def test_background_loop_checks_and_wakes_on_config_change(make_checker, github, update_settings):
    github.commit(LOCAL_SHA)
    github.no_release()
    update_settings["enabled"] = False
    checker = make_checker()
    checker.start()
    try:
        await asyncio.sleep(0.05)
        assert github.requests == []

        update_settings["enabled"] = True
        checker._on_config_changed(config_manager.settings)
        for _ in range(50):
            if checker.get_status()["last_checked"]:
                break
            await asyncio.sleep(0.02)
        assert checker.get_status()["comparison"]["status"] == "identical"
    finally:
        await checker.stop()
    assert checker._on_config_changed not in config_manager._listeners


# --- Dismissal and API endpoints -------------------------------------------------------------


@pytest.fixture
def api_checker(monkeypatch, make_checker):
    checker = make_checker()
    for attr in ("build_info", "transport", "_state_path_override", "_state", "_state_loaded"):
        monkeypatch.setattr(update_checker, attr, getattr(checker, attr))
    return update_checker


async def test_dismiss_hides_until_newer_commit(api_checker, github, update_settings, monkeypatch):
    saved = {}

    def fake_update_and_reload(path_keys, value):
        saved[".".join(path_keys)] = value
        update_settings["dismissed"] = value
        return True

    monkeypatch.setattr(config_manager, "update_and_reload", fake_update_and_reload)
    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA)
    github.no_release()
    await api_checker.check_now()

    status = api_checker.dismiss()
    assert saved == {"update_check.dismissed": REMOTE_SHA}
    assert status["dismissed"] and not status["notify"] and status["update_available"]

    github.commit(NEWER_SHA)
    github.compare(LOCAL_SHA, NEWER_SHA, ahead_by=4)
    status = await api_checker.check_now()
    assert status["notify"] and not status["dismissed"]


def test_dismiss_without_update_is_rejected(api_checker):
    with pytest.raises(ValueError):
        api_checker.dismiss()


async def test_version_endpoints(client, api_checker, github, update_settings, monkeypatch):
    monkeypatch.setattr(
        config_manager,
        "update_and_reload",
        lambda keys, value: update_settings.__setitem__("dismissed", value) or True,
    )

    response = await client.get("/api/version")
    assert response.status_code == 200
    body = response.json()
    assert body["current"]["version"] == __version__
    assert body["last_checked"] is None

    assert (await client.post("/api/version/dismiss")).status_code == 400

    github.commit(REMOTE_SHA)
    github.compare(LOCAL_SHA, REMOTE_SHA, ahead_by=2)
    github.no_release()
    response = await client.post("/api/version/check")
    assert response.status_code == 200
    assert response.json()["notify"] is True

    response = await client.post("/api/version/dismiss")
    assert response.status_code == 200
    assert response.json()["dismissed"] is True
    assert (await client.get("/api/version")).json()["notify"] is False


async def test_settings_page_contains_update_section_after_credentials(client):
    html = (await client.get("/settings")).text
    assert 'id="update-settings-section"' in html
    assert html.index('id="credentials-form"') < html.index('id="update-settings-section"') < html.index(
        'id="polling-settings-form"'
    )
    assert "/static/js/updateSettings.js" in html


async def test_base_template_loads_update_notifier(client):
    html = (await client.get("/")).text
    assert 'id="app-version-indicator"' in html
    assert "/static/js/updateNotifier.js" in html


def test_github_api_url_is_https():
    assert GITHUB_API_URL.startswith("https://")
