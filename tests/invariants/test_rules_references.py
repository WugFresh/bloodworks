"""Keep repository references public and the agent rule index consistent."""

import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

from . import REPO_ROOT

# Keep private names out of tracked content, including this guardrail.
PRIVATE_NAME = "wugfresh" + "os"


def check_public_references(root: Path) -> None:
    # Git limits the search to tracked files. -a includes binary files.
    for options in ([], ["--cached"]):
        status = subprocess.run(
            ["git", "grep", "-aiFq", *options, "-e", PRIVATE_NAME, "--"],
            cwd=root,
            check=False,
        ).returncode
        if status == 0:
            raise AssertionError("Private project reference in tracked content")
        if status != 1:
            raise RuntimeError(f"Tracked content scan failed (git grep exited {status})")


def check_public_metadata(title: str, body: str, messages: str) -> None:
    for field, text in (
        ("title", title),
        ("description", body),
        ("commit messages", messages),
    ):
        if PRIVATE_NAME in text.casefold():
            raise AssertionError(f"Private project reference in {field}")


def test_public_references():
    check_public_references(REPO_ROOT)
    if event := os.getenv("GUARDRAIL_PR_EVENT"):
        pr = json.loads(Path(event).read_text(encoding="utf-8"))["pull_request"]
        messages = subprocess.check_output(
            [
                "git",
                "log",
                "--format=%B",
                f"{pr['base']['sha']}..{pr['head']['sha']}",
                "--",
            ],
            cwd=REPO_ROOT,
        )
        check_public_metadata(
            pr["title"], pr["body"] or "", messages.decode(errors="replace")
        )


def check_rules(root: Path) -> None:
    adapter = (root / "CLAUDE.md").read_text(encoding="utf-8")
    assert adapter.splitlines() == ["@AGENTS.md"], (
        "CLAUDE.md must contain only @AGENTS.md"
    )
    index = (root / "AGENTS.md").read_text(encoding="utf-8")
    # A Markdown link may repeat its path as the label. Count its target once.
    index = re.sub(r"\[[^\]\n]*\]\(([^)\n]+)\)", r"\1", index)
    rules = list((root / ".cursor/rules").glob("*.mdc"))
    assert rules, "No .cursor/rules/*.mdc files found"
    expected = Counter(p.relative_to(root).as_posix() for p in rules)
    actual = Counter(re.findall(r"\.cursor/rules/[\w.-]+\.mdc\b", index))
    assert actual == expected, (
        f"AGENTS.md rule index: missing {expected - actual}; stale or duplicated {actual - expected}"
    )


def test_rules_references():
    check_rules(REPO_ROOT)
