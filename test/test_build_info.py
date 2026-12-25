import pytest

from backend.build_info import BuildInfoProvider, GitMetadataReader, installed_package_version
from backend.version import __version__

SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40


def _make_git(root, head, loose_refs=None, packed_refs=None):
    git_dir = root / ".git"
    git_dir.mkdir(parents=True)
    (git_dir / "HEAD").write_text(head + "\n", encoding="utf-8")
    for ref, sha in (loose_refs or {}).items():
        ref_path = git_dir / ref
        ref_path.parent.mkdir(parents=True, exist_ok=True)
        ref_path.write_text(sha + "\n", encoding="utf-8")
    if packed_refs:
        lines = ["# pack-refs with: peeled fully-peeled sorted"]
        for ref, sha in packed_refs.items():
            lines.append(f"{sha} {ref}")
            lines.append(f"^{SHA_C}")  # Peeled tag line must be ignored.
        (git_dir / "packed-refs").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return git_dir


def test_reads_loose_branch_ref(tmp_path):
    _make_git(tmp_path, "ref: refs/heads/main", loose_refs={"refs/heads/main": SHA_A})
    assert GitMetadataReader(tmp_path).read() == {"commit": SHA_A, "branch": "main"}


def test_reads_packed_ref_when_loose_ref_missing(tmp_path):
    _make_git(
        tmp_path,
        "ref: refs/heads/feature/x",
        packed_refs={"refs/heads/main": SHA_A, "refs/heads/feature/x": SHA_B},
    )
    assert GitMetadataReader(tmp_path).read() == {"commit": SHA_B, "branch": "feature/x"}


def test_loose_ref_takes_precedence_over_packed_ref(tmp_path):
    _make_git(
        tmp_path,
        "ref: refs/heads/main",
        loose_refs={"refs/heads/main": SHA_B},
        packed_refs={"refs/heads/main": SHA_A},
    )
    assert GitMetadataReader(tmp_path).read()["commit"] == SHA_B


def test_detached_head(tmp_path):
    _make_git(tmp_path, SHA_A.upper())
    assert GitMetadataReader(tmp_path).read() == {"commit": SHA_A, "branch": None}


def test_worktree_git_file_with_commondir(tmp_path):
    main_git = _make_git(tmp_path / "main", "ref: refs/heads/main", packed_refs={"refs/heads/wt": SHA_B})
    worktree_git = main_git / "worktrees" / "wt"
    worktree_git.mkdir(parents=True)
    (worktree_git / "HEAD").write_text("ref: refs/heads/wt\n", encoding="utf-8")
    (worktree_git / "commondir").write_text("../..\n", encoding="utf-8")
    checkout = tmp_path / "wt"
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {worktree_git}\n", encoding="utf-8")

    assert GitMetadataReader(checkout).read() == {"commit": SHA_B, "branch": "wt"}


def test_missing_git_and_garbage_are_tolerated(tmp_path):
    assert GitMetadataReader(tmp_path).read() == {"commit": None, "branch": None}
    other = tmp_path / "other"
    _make_git(other, "ref: refs/heads/main", loose_refs={"refs/heads/main": "not-a-sha"})
    assert GitMetadataReader(other).read() == {"commit": None, "branch": "main"}


def test_provider_prefers_environment_override(tmp_path):
    _make_git(tmp_path, "ref: refs/heads/main", loose_refs={"refs/heads/main": SHA_A})
    info = BuildInfoProvider(
        tmp_path, environ={"APP_GIT_SHA": SHA_B, "APP_GIT_BRANCH": "release"}, package_version=lambda _name: "7.1.0"
    ).get()
    assert info == {
        "version": __version__,
        "commit": SHA_B,
        "short_commit": SHA_B[:7],
        "branch": "release",
        "source": "env",
        "channel": "source",
        "pytoyoda_version": "7.1.0",
    }


def test_provider_ignores_empty_or_invalid_env_and_uses_git(tmp_path):
    _make_git(tmp_path, "ref: refs/heads/main", loose_refs={"refs/heads/main": SHA_A})
    for env in ({"APP_GIT_SHA": ""}, {"APP_GIT_SHA": "1234"}):
        info = BuildInfoProvider(tmp_path, environ=env).get()
        assert info["commit"] == SHA_A
        assert info["branch"] == "main"
        assert info["source"] == "git"


def test_provider_without_any_commit(tmp_path):
    info = BuildInfoProvider(tmp_path, environ={}).get()
    assert info["commit"] is None and info["short_commit"] is None and info["source"] is None
    assert info["version"] == __version__


@pytest.mark.parametrize(
    "value, channel",
    [
        ("image", "image"),
        (" IMAGE ", "image"),
        ("addon", "addon"),
        ("source", "source"),
        ("", "source"),
        ("snap", "source"),
    ],
)
def test_provider_install_channel(tmp_path, caplog, value, channel):
    assert BuildInfoProvider(tmp_path, environ={"APP_INSTALL_CHANNEL": value}).get()["channel"] == channel
    assert ("Ignoring unknown APP_INSTALL_CHANNEL" in caplog.text) == (value == "snap")


def test_provider_caches_result(tmp_path):
    git_dir = _make_git(tmp_path, "ref: refs/heads/main", loose_refs={"refs/heads/main": SHA_A})
    provider = BuildInfoProvider(tmp_path, environ={})
    assert provider.get()["commit"] == SHA_A
    (git_dir / "refs" / "heads" / "main").write_text(SHA_B, encoding="utf-8")
    assert provider.get()["commit"] == SHA_A


def test_provider_reads_pytoyoda_version_once(tmp_path):
    calls = []

    def package_version(name):
        calls.append(name)
        return "7.0.3"

    provider = BuildInfoProvider(tmp_path, environ={}, package_version=package_version)
    assert provider.get()["pytoyoda_version"] == "7.0.3"
    assert provider.get()["pytoyoda_version"] == "7.0.3"
    assert calls == ["pytoyoda"]


def test_installed_package_version_reads_real_metadata():
    from importlib import metadata

    assert installed_package_version("pytoyoda") == metadata.version("pytoyoda")


def test_installed_package_version_missing_package_returns_none(caplog):
    assert installed_package_version("surely-not-an-installed-package-xyz") is None
    assert "not installed" in caplog.text
