"""Static repository conventions that are cheap to check and easy to regress."""

from __future__ import annotations

from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROOTS = ("server", "client", "mods", "tests", "tools")
SOURCE_SUFFIXES = frozenset({".py", ".js", ".css", ".html"})
MAX_LINES = 1200

# Known debt: existing files awaiting a split. Do not add new entries.
KNOWN_OVERSIZED = frozenset({
    "client/app/js/board/board.js",
    "client/app/js/ui.js",
})


def _source_files() -> list[Path]:
    files: list[Path] = []
    for root_name in SOURCE_ROOTS:
        root = REPO_ROOT / root_name
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix not in SOURCE_SUFFIXES:
                continue
            if any(part in {"__pycache__", "vendor", "node_modules"} for part in path.parts):
                continue
            files.append(path)
    return files


def _line_count(path: Path) -> int:
    with path.open(encoding="utf-8", errors="ignore") as handle:
        return sum(1 for _ in handle)


class SourceSizeTests(unittest.TestCase):
    def test_first_party_sources_stay_under_the_line_limit(self) -> None:
        offenders = []
        for path in _source_files():
            relative = path.relative_to(REPO_ROOT).as_posix()
            if relative in KNOWN_OVERSIZED:
                continue
            if _line_count(path) > MAX_LINES:
                offenders.append(f"{relative}: {_line_count(path)} lines")
        self.assertEqual(offenders, [], "Split files over 1200 lines:\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
