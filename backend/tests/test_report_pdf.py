"""分析レポートPDFの表示のテスト。外部への通信もDBも使わない。

analyzer が作った結果を generate_report に通し、PDFに書かれる文字列を確かめる
(関数単体のテストでは、analyzer と reporter のあいだのキー名の食い違いを検出できないため)。
例文はすべて架空。実際のセッションの発言や氏名を入れないこと。

実行: cd backend && python -m pytest tests/test_report_pdf.py
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules import analyzer, reporter  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

TRANSCRIPTION = {
    "duration_seconds": 1800.0,
    "coach_word_count": 300,
    "client_word_count": 700,
    "utterances": [
        {"speaker": "コーチ", "text": "今日はどんなことを話したいですか。", "start": 0},
        {"speaker": "クライアント", "text": "来月の発表の準備について話したいです。", "start": 5000},
    ],
}


@pytest.fixture
def written(monkeypatch):
    """PDFに書かれた文字列を順に集める。フォントが無い環境ではスキップする。"""
    if not Path(reporter._FONT_REGULAR).exists():
        # 本番(Linux)は IPA フォント。ローカルではリポジトリ直下の Meiryo を使う
        regular, bold = REPO_ROOT / "meiryo_regular.ttf", REPO_ROOT / "meiryo_bold.ttf"
        if not (regular.exists() and bold.exists()):
            pytest.skip("日本語フォントが見つかりません")
        monkeypatch.setattr(reporter, "_FONT_REGULAR", str(regular))
        monkeypatch.setattr(reporter, "_FONT_BOLD", str(bold))

    texts: list[str] = []
    calls: list[dict] = []
    original_cell = reporter.CoachingReportPDF.cell
    original_multi_cell = reporter.CoachingReportPDF.multi_cell

    def cell(self, w=None, h=None, text="", *args, **kwargs):
        texts.append(text)
        return original_cell(self, w, h, text, *args, **kwargs)

    def multi_cell(self, w, h=None, text="", *args, **kwargs):
        if not kwargs.get("dry_run"):
            texts.append(text)
            calls.append(kwargs)
        return original_multi_cell(self, w, h, text, *args, **kwargs)

    monkeypatch.setattr(reporter.CoachingReportPDF, "cell", cell)
    monkeypatch.setattr(reporter.CoachingReportPDF, "multi_cell", multi_cell)
    return SimpleNamespace(texts=texts, multi_cell_calls=calls)


def _improvement():
    return {"proposal": "提案の本文", "mentor_advice": "助言の本文", "next_action": "次の一歩"}


def _summary_competency(comp_id: int, score: int = 4) -> dict:
    """コンピテンシー1・2の形(総合スコアと quotes)"""
    return {
        "id": comp_id, "name": analyzer.COMP_NAMES[comp_id], "score": score,
        "comment": f"コンピテンシー{comp_id}の評価コメント",
        "quotes": [f"引用{comp_id}-1", f"引用{comp_id}-2"],
        "improvements": [_improvement()],
    }


def _marker_competency(comp_id: int, unobserved: tuple[str, ...] = ()) -> dict:
    """コンピテンシー3〜8の形(markers に根拠を持ち、quotes は持たない)"""
    markers = []
    for m in analyzer.PCC_MARKERS[comp_id]:
        observed = m["id"] not in unobserved
        markers.append({
            "id": m["id"], "observed": observed,
            "evidence": f"観察された発言 {m['id']}" if observed else f"足りなかった点 {m['id']}",
        })
    return {
        "id": comp_id, "name": analyzer.COMP_NAMES[comp_id],
        "comment": f"コンピテンシー{comp_id}の評価コメント",
        "markers": markers, "improvements": [_improvement()],
    }


def _raw_analysis(unobserved: tuple[str, ...] = (), mcc_scores: list[int] | None = None) -> dict:
    """Claude が返す形の分析結果(後処理の前)"""
    mcc_scores = mcc_scores or []
    return {
        "overall_summary": "全体の総評",
        "qualification_comment": "参考水準についてのコメント",
        "strengths_improvements": {"strengths": ["強み"], "improvements": ["改善点"], "overall_comment": "総合コメント"},
        "competencies": [_summary_competency(1), _summary_competency(2)]
        + [_marker_competency(cid, unobserved) for cid in range(3, 9)],
        "mcc_evaluation": {"axes": [
            {"id": axis["id"], "name": axis["name"], "score": score, "comment": "評価の根拠"}
            for axis, score in zip(analyzer.MCC_AXES, mcc_scores)
        ]},
    }


def _analyze(monkeypatch, raw: dict, utterances=None, **kwargs) -> dict:
    """Claude の応答を差し替えて analyze_session を通す(後処理は本物)"""

    class FakeStream:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get_final_message(self):
            return SimpleNamespace(
                stop_reason="end_turn",
                usage=SimpleNamespace(output_tokens=1),
                content=[SimpleNamespace(type="text", text=json.dumps(raw, ensure_ascii=False))],
            )

    fake_client = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: FakeStream()))
    monkeypatch.setattr(analyzer.anthropic, "Anthropic", lambda **kw: fake_client)
    return analyzer.analyze_session(utterances or TRANSCRIPTION["utterances"], **kwargs)


def _mcc_line(texts: list[str]) -> str:
    lines = [t for t in texts if " MCC" in t and ("基準" in t or "判定対象外" in t)]
    assert len(lines) == 1, lines
    return lines[0]


# ---------------------------------------------------------------------------
# 1. MCCの参考水準
# ---------------------------------------------------------------------------

# 41項目のうち4つが未観察 = 充足率 90%
_FOUR_UNOBSERVED = ("3.2", "5.5", "6.4", "8.9")


@pytest.mark.parametrize("mcc_scores, icon, shown_score", [
    ([5, 5, 5, 4, 4], "◎", "4.6"),
    ([5, 4, 4, 4, 4], "△", "4.2"),
    ([4, 4, 4, 4, 3], "×", "3.8"),
])
def test_mcc_line_uses_mcc_evaluation_average(written, monkeypatch, tmp_path, mcc_scores, icon, shown_score):
    analysis = _analyze(monkeypatch, _raw_analysis(_FOUR_UNOBSERVED, mcc_scores))
    assert analysis["pcc_fulfillment_rate"] == pytest.approx(0.902, abs=0.001)

    reporter.generate_report(analysis, TRANSCRIPTION, tmp_path)

    line = _mcc_line(written.texts)
    assert line.startswith(f"{icon} MCC")
    # 平均スコアではなく、比べている値(MCC質的評価)と基準を表示する
    assert f"MCC質的評価 {shown_score} / 基準 4.5" in line


def test_mcc_line_is_not_applicable_without_mcc_evaluation(written, monkeypatch, tmp_path):
    # 充足率は90%だが、MCC質的評価が返ってこなかった
    analysis = _analyze(monkeypatch, _raw_analysis(_FOUR_UNOBSERVED, mcc_scores=[]))
    assert analysis["mcc_evaluation"]["avg_score"] is None

    reporter.generate_report(analysis, TRANSCRIPTION, tmp_path)

    line = _mcc_line(written.texts)
    assert "判定対象外" in line
    assert "×" not in line and "要練習" not in line


def test_mcc_line_shows_reason_when_fulfillment_is_low(written, monkeypatch, tmp_path):
    # コンピテンシー8の10項目すべてが未観察 = 充足率 76%。MCC質的評価が付いていても使わない
    unobserved = tuple(m["id"] for m in analyzer.PCC_MARKERS[8])
    analysis = _analyze(monkeypatch, _raw_analysis(unobserved, [5, 5, 5, 5, 5]))

    reporter.generate_report(analysis, TRANSCRIPTION, tmp_path)

    line = _mcc_line(written.texts)
    assert "判定対象外" in line and "充足率 76%" in line
    assert "×" not in line


def test_acc_and_pcc_lines_are_unchanged(written, monkeypatch, tmp_path):
    analysis = _analyze(monkeypatch, _raw_analysis(_FOUR_UNOBSERVED, [5, 5, 5, 4, 4]))
    reporter.generate_report(analysis, TRANSCRIPTION, tmp_path)

    assert "◎ ACC（参考基準スコア 3.0）：参考水準を満たしています" in written.texts
    assert "◎ PCC（参考基準スコア 3.8）：参考水準を満たしています" in written.texts


# ---------------------------------------------------------------------------
# 2. コンピテンシー別の根拠
# ---------------------------------------------------------------------------

def _section(texts: list[str], comp_id: int) -> list[str]:
    """コンピテンシー1件ぶんの文字列を切り出す"""
    start = texts.index(f"{comp_id}. {analyzer.COMP_NAMES[comp_id]}")
    end = len(texts)
    if comp_id < 8:
        end = texts.index(f"{comp_id + 1}. {analyzer.COMP_NAMES[comp_id + 1]}")
    else:
        end = next((i for i in range(start, len(texts)) if texts[i].startswith("4. ")), len(texts))
    return texts[start:end]


def test_marker_evidence_is_shown_for_competencies_3_to_8(written, monkeypatch, tmp_path):
    analysis = _analyze(monkeypatch, _raw_analysis(("3.2",), [5, 5, 5, 4, 4]))
    reporter.generate_report(analysis, TRANSCRIPTION, tmp_path)

    for comp_id in range(3, 9):
        section = _section(written.texts, comp_id)
        assert "根拠となる発言" in section
        first_marker = analyzer.PCC_MARKERS[comp_id][0]["id"]
        assert any(f"観察された発言 {first_marker}" in t for t in section)

    section3 = _section(written.texts, 3)
    assert "観察されなかった項目と理由" in section3
    # 何の項目かが分かるように、項目の文言を添える
    marker_text = next(m["text"] for m in analyzer.PCC_MARKERS[3] if m["id"] == "3.2")
    assert any("3.2" in t and marker_text in t for t in section3)
    assert any("足りなかった点 3.2" in t for t in section3)
    # 観察されなかった項目の理由を「根拠となる発言」に混ぜない
    evidence_part = section3[section3.index("根拠となる発言"):section3.index("観察されなかった項目と理由")]
    assert not any("足りなかった点" in t for t in evidence_part)

    # すべて観察されたコンピテンシーには、空の見出しを出さない
    assert "観察されなかった項目と理由" not in _section(written.texts, 4)


def test_quotes_of_competencies_1_and_2_are_shown_as_before(written, monkeypatch, tmp_path):
    analysis = _analyze(monkeypatch, _raw_analysis())
    reporter.generate_report(analysis, TRANSCRIPTION, tmp_path)

    for comp_id in (1, 2):
        section = _section(written.texts, comp_id)
        heading = section.index("根拠となる発言")
        assert section[heading + 1:heading + 3] == [f"  引用{comp_id}-1", f"  引用{comp_id}-2"]
        assert "観察されなかった項目と理由" not in section


def test_empty_headings_are_not_printed(written, monkeypatch, tmp_path):
    raw = _raw_analysis()
    raw["competencies"][0]["quotes"] = []
    raw["competencies"][0]["improvements"] = []
    for marker in raw["competencies"][2]["markers"]:
        marker["evidence"] = ""
    analysis = _analyze(monkeypatch, raw)
    reporter.generate_report(analysis, TRANSCRIPTION, tmp_path)

    section1 = _section(written.texts, 1)
    assert "根拠となる発言" not in section1 and "改善提案" not in section1
    assert "根拠となる発言" not in _section(written.texts, 3)


# ---------------------------------------------------------------------------
# 6. 折り返し
# ---------------------------------------------------------------------------

def test_body_text_is_left_aligned_and_wrapped_by_character(written, monkeypatch, tmp_path):
    raw = _raw_analysis(("3.2",), [5, 5, 5, 4, 4])
    raw["deep_dive"] = {
        "core_patterns": "全体の傾向",
        "focus_theme": {"title": "重点テーマ", "detail": "理由"},
        "practice_steps": ["練習その一", "練習その二"],
    }
    raw["diff_comment"] = "前回との比較"
    analysis = _analyze(monkeypatch, raw, deep=True, prev_summary="前回分析日: 2026-01-01")
    reporter.generate_report(analysis, TRANSCRIPTION, tmp_path, diff_comment=analysis["diff_comment"])

    assert written.multi_cell_calls
    for kwargs in written.multi_cell_calls:
        assert kwargs.get("align") == "L" and kwargs.get("wrapmode") == "CHAR"


def test_number_and_body_start_on_the_same_line(written):
    pdf = reporter.CoachingReportPDF()
    pdf.add_page()
    pdf._set_font_regular(10)
    width = pdf.w - pdf.l_margin - pdf.r_margin
    step = "  1. " + "空白を含まない日本語の長い文は一語として扱われるため折り返しの位置に注意が必要です" * 3

    lines = pdf.body_text(width, 6, step, dry_run=True, output="LINES")

    assert len(lines) > 1
    assert lines[0].startswith("  1. 空白を含まない")


def test_lines_do_not_break_inside_words_or_before_punctuation(written):
    pdf = reporter.CoachingReportPDF()
    pdf.add_page()
    pdf._set_font_regular(10)
    sentence = "問いを short にして、クライアントの autonomy を尊重する（間を十分にとる）ことが大切です。"
    words = {"short", "autonomy"}

    # 幅を少しずつ変えて、折り返しの位置をずらしながら確かめる
    for width in range(60, 190, 3):
        lines = pdf.body_text(width, 6, sentence * 4, dry_run=True, output="LINES")
        assert "".join(lines).replace(" ", "") == (sentence * 4).replace(" ", "")
        for line in lines:
            assert line[0] not in "、。）", (width, line)
            assert line[-1] != "（", (width, line)
            assert pdf.get_string_width(line) <= width - 2 * pdf.c_margin
        for word in words:
            assert sum(line.count(word) for line in lines) == 4, (width, word)


def test_text_longer_than_a_line_without_break_points_is_still_wrapped(written):
    pdf = reporter.CoachingReportPDF()
    pdf.add_page()
    pdf._set_font_regular(10)
    width = pdf.w - pdf.l_margin - pdf.r_margin

    lines = pdf.body_text(width, 6, "https://example.com/" + "a" * 200, dry_run=True, output="LINES")

    assert len(lines) > 1
    assert all(pdf.get_string_width(line) <= width - 2 * pdf.c_margin for line in lines)
