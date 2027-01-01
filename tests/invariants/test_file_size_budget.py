"""Consider splitting around 800 lines. Only the backstop and ratchet fail CI."""

from pathlib import Path

from . import REPO_ROOT, sources

BACKSTOP_LINES = 1200
# Repository-relative path -> current ceiling. Justify each exception here;
# lower it as the file shrinks, then remove it once below the backstop.
ALLOWLIST: dict[str, int] = {}


def check_budget(root: Path, budgets=ALLOWLIST) -> None:
    oversized = {}
    for path in sources(root):
        with path.open(encoding="utf-8") as stream:
            lines = sum(1 for _ in stream)
        if lines > BACKSTOP_LINES:
            rel = path.relative_to(root).as_posix()
            oversized[rel] = lines
            limit = budgets.get(rel, BACKSTOP_LINES)
            assert lines <= limit, (
                f"{rel}: {lines} lines exceeds {limit}; split this module"
            )
    stale = budgets.keys() - oversized.keys()
    assert not stale, f"Retire stale file size exceptions: {sorted(stale)}"


def test_no_new_god_files_and_no_regression():
    check_budget(REPO_ROOT)
