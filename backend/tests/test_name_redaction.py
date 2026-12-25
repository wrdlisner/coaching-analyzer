"""分析結果に残った氏名を伏字にする後処理のテスト。外部への通信もDBも使わない。

氏名・発言はすべて架空。実際のセッションの発言や氏名を入れないこと。

実行: cd backend && python -m pytest tests/test_name_redaction.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules import analyzer  # noqa: E402
from test_report_pdf import _analyze, _raw_analysis  # noqa: E402


def _utterances(*pairs):
    return [{"speaker": speaker, "text": text, "start": i * 1000} for i, (speaker, text) in enumerate(pairs)]


UTTERANCES = _utterances(
    ("コーチ", "桜庭さん、今日はどんなことを話したいですか。"),
    ("クライアント", "お客さんへの提案がうまくいかなくて。上司の氷室さんにも相談したんですが。"),
    ("コーチ", "氷室さんに相談したとき、桜庭さんはどう感じましたか。"),
    ("クライアント", "氷室さんは、皆さんの前で話す練習をたくさんするといいと言っていました。"),
    ("コーチ", "お客さんや皆さんの前に立つとき、桜庭さんが大切にしたいことは何でしょう。奥さんには話しましたか。"),
    ("クライアント", "担当者さんにも部長さんにも、まだ話していません。"),
    ("コーチ", "担当者さんや部長さん、スタッフさんに伝えるとしたら、どこから始めますか。"),
)


def test_client_name_is_found_and_generic_words_are_not():
    replacements = analyzer.find_name_replacements(UTTERANCES)

    assert replacements["桜庭"] == analyzer.CLIENT_NAME_LABEL
    # クライアントも同じように口にする名前は第三者とみなす
    assert replacements["氷室"] == analyzer.OTHER_NAME_LABEL
    assert set(replacements) == {"桜庭", "氷室"}


def test_katakana_and_latin_names_are_found():
    utterances = _utterances(
        ("コーチ", "ミラーさん、前回からいかがでしたか。"),
        ("クライアント", "たくさん試しました。"),
        ("コーチ", "Reedさんとの打ち合わせはどうでしたか。"),
        ("クライアント", "Reedさんとは、じっくり話せました。"),
    )

    assert analyzer.find_name_replacements(utterances) == {
        "ミラー": analyzer.CLIENT_NAME_LABEL,
        "Reed": analyzer.OTHER_NAME_LABEL,
    }


def test_no_candidates_means_no_change():
    utterances = _utterances(
        ("コーチ", "皆さんの前で話すとき、何が起きていますか。"),
        ("クライアント", "たくさん準備しても、お客さんの反応が気になります。"),
    )
    assert analyzer.find_name_replacements(utterances) == {}

    value = {"a": ["皆さんの前で話す", {"b": "お客さんの反応"}], "c": 3}
    assert analyzer.redact_names(value, {}) == value


def test_names_are_removed_from_every_field(monkeypatch):
    raw = _raw_analysis(("3.2",), [5, 5, 5, 4, 4])
    leak = "コーチ「桜庭さんが大切にしたいことは何でしょう」と、氷室さんの助言・お客さん・皆さん・奥さん・部長さんへの言及"
    raw["overall_summary"] = leak
    raw["qualification_comment"] = leak
    raw["strengths_improvements"] = {"strengths": [leak], "improvements": [leak], "overall_comment": leak}
    for comp in raw["competencies"]:
        comp["comment"] = leak
        comp["improvements"] = [{"proposal": leak, "mentor_advice": leak, "next_action": leak}]
        if "quotes" in comp:
            comp["quotes"] = [leak, leak]
        for marker in comp.get("markers", []):
            marker["evidence"] = leak
    for axis in raw["mcc_evaluation"]["axes"]:
        axis["comment"] = leak
    raw["deep_dive"] = {
        "core_patterns": leak,
        "focus_theme": {"title": "桜庭様の強みを活かす", "detail": leak},
        "practice_steps": [leak, "桜庭氏の言葉をそのまま返す"],
    }
    raw["diff_comment"] = leak

    analysis = _analyze(monkeypatch, raw, utterances=UTTERANCES, deep=True, prev_summary="前回分析日: 2026-01-01")

    dumped = json.dumps(analysis, ensure_ascii=False)
    assert "桜庭" not in dumped and "氷室" not in dumped
    assert analysis["overall_summary"] == (
        "コーチ「クライアントさんが大切にしたいことは何でしょう」と、"
        "○○さんの助言・お客さん・皆さん・奥さん・部長さんへの言及"
    )
    assert analysis["deep_dive"]["focus_theme"]["title"] == "クライアントさんの強みを活かす"
    assert analysis["deep_dive"]["practice_steps"][1] == "クライアントさんの言葉をそのまま返す"
    # 一般語は残る
    for word in ("お客さん", "皆さん", "奥さん", "部長さん"):
        assert dumped.count(word) == dumped.count("○○さんの助言")
    # 伏字にしても、スコアの計算に使う値は変わらない
    assert analysis["pcc_fulfillment_rate"] > 0.9
    assert analysis["mcc_evaluation"]["avg_score"] == 4.6


def test_words_that_only_contain_the_name_are_kept():
    # 敬称の付かない形は置き換えない(姓と同じ字を含む別の言葉を壊さないため)
    replacements = {"林": analyzer.CLIENT_NAME_LABEL}
    text = "林さんは森林の散歩を続けている。"
    assert analyzer.redact_names(text, replacements) == "クライアントさんは森林の散歩を続けている。"
