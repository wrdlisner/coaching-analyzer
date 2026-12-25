"""AIに渡す分析指示(プロンプト)の組み立てのテスト。外部への通信はしない。

判定そのもの(AIがどう評価するか)はここでは確かめられない。
指示が条件どおりに入っているかだけを見る。

実行: cd backend && python -m pytest tests/test_analysis_prompt.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules import analyzer  # noqa: E402

TRANSCRIPT = "[00:00] コーチ: 今日はどんなことを話したいですか。"
PREV = "前回分析日: 2026-01-01\n前回の改善指摘:\n- 合意の確認"


def test_engine_version_was_bumped_with_the_prompt_change():
    assert analyzer.ENGINE_VERSION == "2.2"


def test_function_based_evaluation_rules_are_always_included():
    for kwargs in ({}, {"deep": True}, {"prev_summary": PREV}, {"evaluation_mode": analyzer.EVAL_MODE_ACC}):
        prompt = analyzer.build_prompt(TRANSCRIPT, False, **kwargs)
        assert "【機能で評価する】" in prompt
        assert "定型の質問をしたかではなく" in prompt
        # 甘くしすぎないための歯止め
        assert "コーチが拾わずに流した場合は「観察された」としない" in prompt
        assert "何が足りなかったかを evidence に書く" in prompt


def test_outcome_marker_rule_follows_the_evaluation_mode():
    standard = analyzer.build_prompt(TRANSCRIPT, False)
    acc = analyzer.build_prompt(TRANSCRIPT, False, evaluation_mode=analyzer.EVAL_MODE_ACC)

    assert "特に3.2（判断のものさし）" in standard and "特にA3.2" not in standard
    assert "特にA3.2（成果の合意）" in acc and "特に3.2" not in acc


def test_prev_summary_is_limited_to_the_diff_comment():
    prompt = analyzer.build_prompt(TRANSCRIPT, False, deep=True, prev_summary=PREV)

    assert "## 前回分析の要約" in prompt and '"diff_comment"' in prompt
    assert "diff_comment を書くときにだけ使うこと" in prompt
    assert "比較できるのは渡された前回要約1件のみ" in prompt
    assert "同じクライアントとのものとは限らない" in prompt


def test_first_analysis_says_only_one_session_is_given():
    prompt = analyzer.build_prompt(TRANSCRIPT, False, deep=True)

    assert "## 前回分析の要約" not in prompt and '"diff_comment"' not in prompt
    assert "渡されているのは今回の1セッションのトランスクリプトだけ" in prompt
    assert "複数回にわたる傾向を断定しない" in prompt


def test_name_redaction_rule_covers_every_field():
    assert "出力するすべての項目が対象" in analyzer.SYSTEM_PROMPT
    assert "improvements" in analyzer.SYSTEM_PROMPT
