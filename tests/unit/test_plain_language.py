"""What people read must not carry the project's private codes.

The correction log and the code comments use short codes (AE-08, DD-14, R66, B4.4). They mean
nothing to an analyst, and they once reached the screen inside rationales and alerts. Two
checks keep them out: every string the engine can produce, and every description in the API.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from pathlib import Path

from recon.api.main import app
from recon.domain.wording import count_text, money_text, percent_text, status_text

_CODE = re.compile(r"\b(?:AE|DD|IB|DX)-?\d+\b|\b[A-D]\d{1,2}\.\d+\b|\([A-DR]\d+\)|\bR\d{2,3}\b")
_SRC = Path(__file__).resolve().parents[2] / "src" / "recon"
# Names of planted cases in the golden manifest, and field notes for developers. Never shown.
_NOT_SHOWN = {"samples/generator.py", "domain/canonical.py"}


def _strings(path: Path) -> Iterator[tuple[int, str]]:
    """Every string literal that is not a docstring."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bare = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in bare:
            yield node.lineno, node.value


def test_no_string_the_engine_can_show_contains_an_internal_code() -> None:
    found = [
        f"{path.relative_to(_SRC)}:{line}: {text[:80]!r}"
        for path in sorted(_SRC.rglob("*.py"))
        if path.relative_to(_SRC).as_posix() not in _NOT_SHOWN
        for line, text in _strings(path)
        if _CODE.search(text)
    ]
    assert not found, "\n".join(found)


def test_no_text_in_the_api_documentation_contains_an_internal_code() -> None:
    def texts(node: object, where: str) -> Iterator[str]:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("description", "summary", "title") and isinstance(value, str):
                    yield f"{where}: {value}"
                yield from texts(value, f"{where}/{key}")
        elif isinstance(node, list):
            for item in node:
                yield from texts(item, where)

    schema = json.loads(json.dumps(app.openapi()))
    found = [t for t in texts(schema, "") if _CODE.search(t)]
    assert not found, "\n".join(found)


def test_money_is_written_the_way_its_readers_group_it() -> None:
    assert money_text(16_128_975, "INR") == "INR 1,61,289.75"
    assert money_text(1_234_567_890, "INR") == "INR 1,23,45,678.90"
    assert money_text(5, "INR") == "INR 0.05"
    assert money_text(-72_000_000, "INR") == "INR -7,20,000.00"
    assert money_text(31_940_800, "USD") == "USD 319,408.00"
    assert money_text(1_234_567, "JPY") == "JPY 1,234,567"
    assert money_text(1_500, "KWD") == "KWD 1.500"


def test_small_words() -> None:
    assert percent_text("5.735306544083532619997912916") == "5.74%"
    assert (count_text(1, "day"), count_text(0, "day"), count_text(2, "entry", "entries")) == (
        "1 day",
        "0 days",
        "2 entries",
    )
    assert status_text("WRITTEN_OFF") == "written off"
