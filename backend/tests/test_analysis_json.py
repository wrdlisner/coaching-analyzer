"""Claude の出力(JSON)の読み取りと修復のテスト。外部への通信はしない。

実行: cd backend && python -m pytest tests/test_analysis_json.py
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules import analyzer  # noqa: E402


def test_valid_json_is_unchanged():
    doc = '{\n  "a": [1, 2],\n  "b": {"c": "d"}\n}'
    assert analyzer._parse_analysis_json(doc) == {"a": [1, 2], "b": {"c": "d"}}


def test_trailing_commas_are_removed_outside_strings():
    doc = '{\n  "items": [\n    {\n      "id": 1,\n      "text": "a, }",\n    },\n  ],\n}'
    assert analyzer._parse_analysis_json(doc) == {"items": [{"id": 1, "text": "a, }"}]}


def test_missing_commas_between_members_are_inserted():
    doc = (
        '{\n  "a": [1, 2]\n  "b": {"c": "d"}\n  "e": "f"\n'
        '  "g": 3\n  "h": true\n  "i": null\n  "j": 1\n}'
    )
    assert analyzer._parse_analysis_json(doc) == {
        "a": [1, 2], "b": {"c": "d"}, "e": "f", "g": 3, "h": True, "i": None, "j": 1,
    }


def test_trailing_and_missing_commas_together():
    doc = '{\n  "x": "a"\n  "y": [1,2,],\n}'
    assert analyzer._parse_analysis_json(doc) == {"x": "a", "y": [1, 2]}


def test_unescaped_quotes_inside_string_are_repaired():
    doc = '{\n  "advice": "彼は"はい"と言った",\n  "n": 1\n}'
    parsed = analyzer._parse_analysis_json(doc)
    assert parsed["n"] == 1
    assert "はい" in parsed["advice"]


def test_raw_newline_inside_string_is_accepted():
    assert analyzer._parse_analysis_json('{"t": "line1\nline2"}')["t"] == "line1\nline2"


def test_unrecoverable_json_raises_the_original_error():
    with pytest.raises(json.JSONDecodeError):
        analyzer._parse_analysis_json('{"a": [1, 2')


def test_redacted_context_keeps_structure_but_not_content():
    doc = '{\n  "name": "田中さん secret",\n  "deep_dive": {\n    "core": "内容" oops\n  }\n}'
    with pytest.raises(json.JSONDecodeError) as info:
        analyzer._parse_analysis_json(doc)
    context = analyzer._redacted_context(info.value.doc, info.value.pos)
    assert '"deep_dive":' in context and '"core":' in context
    assert "田中" not in context and "secret" not in context and "内容" not in context
    assert "⟦HERE⟧" in context
