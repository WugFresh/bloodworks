"""Shared filesystem helpers for the Blood workspace guardrails."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def sources(root: Path):
    for area in ("apps", "pkg"):
        yield from (root / area).rglob("*.blood")


# Blood uses // comments and double-quoted strings. Preserve quoted manifest
# values (including https://) and line numbers for actionable diagnostics.
_TOKEN = re.compile(
    r'r(?P<hash>#+)".*?"(?P=hash)|"(?:\\.|[^"\\])*"|//[^\n]*', re.DOTALL
)


def blood_text(path: Path, *, manifest=False) -> str:
    def strip(match):
        token = match[0]
        if not token.startswith("//"):
            if manifest:
                return token
            if token.startswith('"') and "${" in token:
                # Interpolations contain executable expressions, not just text.
                return " ".join(re.findall(r"\$\{([^}]*)", token))
        return " " + "\n" * token.count("\n")

    return _TOKEN.sub(strip, path.read_text(encoding="utf-8"))
