"""Application version and semantic-version helpers used by the GitHub update check.

Release process: bump ``__version__`` and push to ``main``. The ``Release`` GitHub
workflow then creates the matching ``vX.Y.Z`` tag and GitHub release automatically.
Use at most three numbers; ``X.Y.Z.N`` tags are image rebuilds with a newer pytoyoda.
"""

import re
from typing import Optional

__version__ = "0.10.0"

# Accepts "1.2.3", "v1.2", "0.2", "1.2.3-beta.1", "1.2.3rc1" and "1.2.3+build5" (build metadata ignored).
_VERSION_PATTERN = re.compile(
    r"^[vV]?(?P<release>\d+(?:\.\d+)*)(?:[-_.]?(?P<pre>[A-Za-z][0-9A-Za-z.\-]*))?(?:\+[0-9A-Za-z.\-]+)?$"
)
_RELEASE_PARTS = 4
_PRERELEASE_TOKEN = re.compile(r"\d+|[a-z]+")


def _prerelease_key(label: str) -> tuple:
    """Splits a pre-release label so numbers compare numerically: beta2 < beta10 < rc1."""
    return tuple((0, int(token)) if token.isdigit() else (1, token) for token in _PRERELEASE_TOKEN.findall(label))


def parse_version(value) -> Optional[tuple]:
    """Parses a version string into a comparable key, or None if it is not a version.

    The key is ``(release_numbers, is_final, prerelease_tokens)`` so that
    ``1.2.0-beta2 < 1.2.0-beta10 < 1.2.0 < 1.2.1`` and ``v1.2 == 1.2.0``.
    """
    if value is None:
        return None
    match = _VERSION_PATTERN.match(str(value).strip())
    if not match:
        return None
    numbers = [int(part) for part in match.group("release").split(".")]
    numbers += [0] * max(0, _RELEASE_PARTS - len(numbers))
    prerelease = (match.group("pre") or "").lower()
    return (tuple(numbers), 0 if prerelease else 1, _prerelease_key(prerelease))


def is_prerelease(value) -> bool:
    """Returns True for parseable versions carrying a pre-release label (e.g. 1.0.0-rc1)."""
    parsed = parse_version(value)
    return bool(parsed and parsed[1] == 0)


def is_newer_version(candidate, current) -> bool:
    """Returns True if 'candidate' is a strictly newer version than 'current' (unparseable -> False)."""
    candidate_key = parse_version(candidate)
    current_key = parse_version(current)
    if candidate_key is None or current_key is None:
        return False
    return candidate_key > current_key
