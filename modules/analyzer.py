"""Claude API によるICFコンピテンシー分析モジュール（v4: ICF 2025版対応・改善提案3層構造化）"""

import json
import logging
import re

import anthropic

logger = logging.getLogger(__name__)

from config import ANTHROPIC_API_KEY, CLAUDE_MODEL, ICF_COMPETENCIES

# ---------------------------------------------------------------------------
# 分析エンジンバージョン
# 運用ルール: プロンプト・マーカー定義・スコアリングロジックを変更するときは
# 必ずこの値をバンプすること（セッションに保存され、グラフの境界線表示や
# 「標準 · v2.0」等のバッジ表記に使われる）。
# メタデータ導入前の旧セッション（DB上NULL）は表示層で v2.0 / standard 扱い。
# ---------------------------------------------------------------------------
# 2.1: ACC評価モード・差分コメントを追加
# 2.2: 定型の質問の有無ではなく、対話の中で働きが実現したかで判定するよう指示を追加。
#      前回要約は差分コメントだけに使い、渡していない回数・期間の傾向を断定しないよう指示を追加。
#      (2.1 以前のスコアとは判定の基準が違うため、単純には比べられない)
ENGINE_VERSION = "2.2"

# 評価モード（ユーザーの目標資格に応じて評価軸を切り替える）
EVAL_MODE_STANDARD = "standard"
EVAL_MODE_ACC = "acc"
EVAL_MODE_LABELS = {"standard": "標準", "acc": "ACC"}

# ---------------------------------------------------------------------------
# PCC相当の評価軸定義（コンピテンシー3〜8）
# ICF PCC Markers（© International Coaching Federation）の考え方を参考に、
# 本ツール独自の表現で記述した評価項目。ICF公式文書の転載・翻訳ではない。
# 各項目が観察対象とする行動はPCCマーカーと対応しており、IDの対応関係も維持している。
# コンピテンシー1・2はPCC公式マーカーが存在しないため総合評価
# ---------------------------------------------------------------------------
PCC_MARKERS: dict[int, list[dict]] = {
    3: [
        {"id": "3.1", "text": "クライアントが今日のセッションで得たい成果を、対話の中で明確にしている"},
        {"id": "3.2", "text": "その成果が達成できたとどう分かるか（判断のものさし）をクライアントと話し合っている"},
        {"id": "3.3", "text": "そのテーマがクライアントにとってなぜ大切なのかを掘り下げている"},
        {"id": "3.4", "text": "成果にたどり着くために今日何を扱う必要があるかをクライアントと整理している"},
        {"id": "3.05", "text": "コーチとクライアントの協働関係がうまく機能しているかに注意を払っている（2025年版で追加された観点）"},
    ],
    4: [
        {"id": "4.1", "text": "クライアントならではの強み・気づき・取り組みを言葉にして尊重を示している"},
        {"id": "4.2", "text": "クライアントを気にかける姿勢（サポート・共感・関心）が応答から伝わっている"},
        {"id": "4.3", "text": "クライアントが感情・懸念・考え・提案を口にしたとき、否定せず受け止めて後押ししている"},
        {"id": "4.4", "text": "コーチ側の発言に対してクライアントが自由に反応できる余地をつくり、どんな反応もそのまま受け入れている"},
    ],
    5: [
        {"id": "5.1", "text": "目の前の課題だけでなく、クライアントという人そのもの（価値観・あり方）に応答している"},
        {"id": "5.2", "text": "クライアントがこのセッションで得たい成果を見失わずに関わり続けている"},
        {"id": "5.3", "text": "セッションの進め方や扱う内容を、コーチではなくクライアントが選べるようにしている"},
        {"id": "5.4", "text": "クライアントをもっと理解しようとする好奇心が関わりに表れている"},
        {"id": "5.5", "text": "沈黙や間をすぐに埋めず、クライアントが考える時間として活かしている"},
    ],
    6: [
        {"id": "6.1", "text": "質問や観察の共有が、それまでにクライアントから聴き取った内容を踏まえたものになっている"},
        {"id": "6.2", "text": "クライアントが選んだ言葉・表現そのものを取り上げて掘り下げている"},
        {"id": "6.3", "text": "クライアントの感情に触れ、そこを掘り下げている"},
        {"id": "6.4", "text": "声のトーンやエネルギーの変化、言葉にならないサインに気づいて取り上げている"},
        {"id": "6.5", "text": "クライアントがいま自分や世界をどう捉えているか（ものの見方）を探っている"},
        {"id": "6.6", "text": "クライアントの話を途中で遮らず最後まで聴いている（コーチングの意図がある介入を除く）"},
        {"id": "6.7", "text": "聴き取った内容を簡潔に言い換え・要約して返している"},
        {"id": "6.06", "text": "複数セッションにわたる傾向・パターンを踏まえて今回の傾聴に活かしている（2025年版で追加された観点）"},
    ],
    7: [
        {"id": "7.1", "text": "クライアントの考え方・感情・価値観・望み・信念・行動そのものについて問いかけている"},
        {"id": "7.2", "text": "クライアントが自分自身について、いまの捉え方の外側に出るような問いを投げかけている"},
        {"id": "7.3", "text": "クライアントが状況について、新しい見方が生まれるような問いを投げかけている"},
        {"id": "7.4", "text": "望む未来・成果に向けて思考や行動が広がるような問いを投げかけている"},
        {"id": "7.5", "text": "コーチの観察や直感を押し付けにならない形で共有し、クライアントの探求の材料にしている"},
        {"id": "7.6", "text": "問いはオープンで一度に一つずつ、クライアントが考え・感じる余裕のあるペースで投げかけている"},
        {"id": "7.7", "text": "コーチの言葉づかいが平易で簡潔である"},
        {"id": "7.8", "text": "会話の大半をクライアントが話せるようにしている"},
        {"id": "7.08", "text": "クライアントの行動・思考・感情のパターンに影響している要因に光を当てている（2025年版で追加された観点）"},
    ],
    8: [
        {"id": "8.1", "text": "冒頭に合意した成果への進み具合を、クライアント自身が振り返るよう促している"},
        {"id": "8.2", "text": "このセッションで自分自身について何が分かったかを、クライアントが言語化するよう促している"},
        {"id": "8.3", "text": "このセッションで状況について何が分かったかを、クライアントが言語化するよう促している"},
        {"id": "8.4", "text": "得られた気づきを今後どう活かすかを、クライアントが考えるよう促している"},
        {"id": "8.5", "text": "セッション後に何を考え・試すかをクライアントと一緒に設計している"},
        {"id": "8.6", "text": "前進のための資源・サポート・想定される障害をクライアントと一緒に検討している"},
        {"id": "8.7", "text": "決めたことをどう実行し続けるか（振り返り・報告の仕組み）をクライアントと一緒に決めている"},
        {"id": "8.8", "text": "クライアントの前進や学びを言葉にして承認している"},
        {"id": "8.9", "text": "セッションの締めくくり方をクライアントと一緒に決めている"},
        {"id": "8.07", "text": "コーチング期間全体を通じた学びの定着と進捗の持続を支援している（2025年版で追加された観点）"},
    ],
}

# ---------------------------------------------------------------------------
# ACC 評価項目定義（コンピテンシー3〜8）
# ICF ACC Minimum Skills Requirements をベースに、PCCマーカーより基礎的・
# 行動観察可能なレベルに落とした評価項目。PCC_MARKERSと同一構造なので、
# 充足率→スコア変換などの後処理はそのまま流用できる。
# ユーザーの目標資格が ACC のとき、この評価軸に切り替わる（evaluation_mode="acc"）。
# ---------------------------------------------------------------------------
ACC_MARKERS: dict[int, list[dict]] = {
    3: [
        {"id": "A3.1", "text": "コーチはクライアントがこのセッションで扱いたいトピックを確認する"},
        {"id": "A3.2", "text": "コーチはセッションの成果（何を得たいか）についてクライアントと合意する"},
        {"id": "A3.3", "text": "コーチはセッション中、合意したトピック・成果に沿って関わり続ける（外れた場合は立ち返る）"},
    ],
    4: [
        {"id": "A4.1", "text": "コーチはクライアントの発言・視点を尊重し、批判や否定をしない"},
        {"id": "A4.2", "text": "コーチはクライアントへの関心・サポートを言葉や相槌で示す"},
        {"id": "A4.3", "text": "コーチはクライアントが安心して話せる雰囲気を維持する"},
    ],
    5: [
        {"id": "A5.1", "text": "コーチはクライアントの発言内容に応答して関わる（用意した質問の消化になっていない）"},
        {"id": "A5.2", "text": "コーチはクライアントに好奇心を向けて関わる"},
        {"id": "A5.3", "text": "コーチは適度な間・沈黙を許容する"},
    ],
    6: [
        {"id": "A6.1", "text": "コーチはクライアントの発言を遮らずに聴く"},
        {"id": "A6.2", "text": "コーチはクライアントの発言を反映・要約して確認する"},
        {"id": "A6.3", "text": "コーチはクライアントの言葉や感情に言及して探求する"},
        {"id": "A6.4", "text": "コーチの傾聴がクライアント中心である（コーチの興味・関心中心になっていない）"},
    ],
    7: [
        {"id": "A7.1", "text": "コーチは主にオープンクエスチョンを使う"},
        {"id": "A7.2", "text": "コーチは一度に一つの質問をする"},
        {"id": "A7.3", "text": "コーチは誘導的でなく、クライアント自身の探求を促す質問をする"},
        {"id": "A7.4", "text": "コーチは助言・提案ではなく質問を中心に関わる"},
    ],
    8: [
        {"id": "A8.1", "text": "コーチはクライアントがセッションの学び・気づきを言語化するよう促す"},
        {"id": "A8.2", "text": "コーチはクライアントがセッション後の行動を決めるよう支援する"},
        {"id": "A8.3", "text": "コーチはクライアントが自ら行動を選択できるようにする（押し付けない）"},
    ],
}

COMP_NAMES = {
    1: "倫理に従った実践",
    2: "コーチングマインドセットの体現",
    3: "合意内容の確立と維持",
    4: "信頼と安心感の育成",
    5: "プレゼンスの維持",
    6: "積極的傾聴",
    7: "気づきの喚起",
    8: "クライアントの成長の促進",
}

# MCC 質的評価軸（PCCマーカー充足率 >= 80% の場合に評価）
MCC_AXES = [
    {"id": "mcc1", "name": "介入の少なさ",       "description": "コーチの発言が短く、クライアントの思考を遮らない"},
    {"id": "mcc2", "name": "質問の深さ",           "description": "表面的な確認ではなく、クライアントの本質的な変容を促す問いかけ"},
    {"id": "mcc3", "name": "クライアントの自律性", "description": "クライアント自身が気づき・決断・行動を選択している"},
    {"id": "mcc4", "name": "存在としてのコーチ",   "description": "技術ではなく、コーチの「在り方」から自然に湧き出る関わり"},
    {"id": "mcc5", "name": "セッションの流れ",     "description": "構造に依存せず、クライアントのニーズに完全に応じた柔軟な展開"},
]

# ---------------------------------------------------------------------------
# 充足率 → スコア変換
# ---------------------------------------------------------------------------
def fulfillment_to_score(rate: float) -> int:
    if rate >= 0.90:
        return 5
    elif rate >= 0.70:
        return 4
    elif rate >= 0.50:
        return 3
    elif rate >= 0.30:
        return 2
    else:
        return 1


# ---------------------------------------------------------------------------
# ICF資格合格可能性判定
# ---------------------------------------------------------------------------
MCC_THRESHOLD = 4.5
MCC_MIN_FULFILLMENT = 0.80


def _format_score(value: float) -> str:
    """スコアを小数1桁で表す。1桁に丸めると基準との大小が変わって見える値は2桁で出す。"""
    return f"{value:.1f}" if abs(round(value, 1) - value) < 1e-9 else f"{value:.2f}"


def get_qualification_statuses(
    avg_score: float,
    pcc_fulfillment_rate: float,
    mcc_avg_score: float | None,
    mcc_reason: str | None = None,
) -> list[dict]:
    """ACC / PCC / MCC の参考水準の判定を返す。

    ACC・PCC は平均スコアを基準と比べる。MCC は平均スコアではなく、MCC質的評価の平均
    (analysis["mcc_evaluation"]["avg_score"])を基準と比べる。
    MCC質的評価が無いとき(充足率80%未満、ACC評価モードなど)は「要練習」ではなく
    「判定対象外」(status="not_applicable")にして、理由を basis に入れる。

    basis は「何と何を比べたか」の表示用の文字列。
    """
    thresholds = {"ACC": 3.0, "PCC": 3.8}
    result = []

    def judge(diff: float) -> tuple[str, str, str]:
        if diff <= 0:
            return "pass", "参考水準を満たしています", "◎"
        if diff <= 0.5:
            return "close", "あと少し", "△"
        return "needs_work", "要練習", "×"

    for name, threshold in thresholds.items():
        status, label, icon = judge(threshold - avg_score)
        result.append({
            "name": name, "threshold": threshold, "status": status, "label": label, "icon": icon,
            "avg_score": avg_score, "basis": f"参考基準スコア {threshold}",
        })

    # MCC: PCCマーカー充足率 >= 80% かつ MCC質的評価平均 >= 4.5
    if pcc_fulfillment_rate >= MCC_MIN_FULFILLMENT and mcc_avg_score is not None:
        status, label, icon = judge(MCC_THRESHOLD - mcc_avg_score)
        basis = f"MCC質的評価 {_format_score(mcc_avg_score)} / 基準 {MCC_THRESHOLD}"
    else:
        status, label, icon = "not_applicable", "判定対象外", "－"
        if mcc_reason:
            basis = mcc_reason
        elif pcc_fulfillment_rate < MCC_MIN_FULFILLMENT:
            basis = f"PCCマーカー充足率 {pcc_fulfillment_rate:.0%}。MCC質的評価は80%以上で行います"
        else:
            basis = "MCC質的評価の結果がありません"
    result.append({
        "name": "MCC", "threshold": MCC_THRESHOLD, "status": status, "label": label, "icon": icon,
        "avg_score": mcc_avg_score, "basis": basis,
    })

    return result


# ---------------------------------------------------------------------------
# プロンプト生成ヘルパー
# ---------------------------------------------------------------------------
def _build_markers_prompt_section(markers_map: dict[int, list[dict]], marker_label: str) -> str:
    lines = []
    for comp_id, markers in markers_map.items():
        lines.append(f"\n**コンピテンシー{comp_id}（{COMP_NAMES[comp_id]}）の{marker_label}**")
        for m in markers:
            lines.append(f"  {m['id']}: {m['text']}")
    return "\n".join(lines)


def _build_comp3_markers_example(markers_map: dict[int, list[dict]]) -> str:
    """コンピテンシー3のmarkers配列のJSON例を評価軸のIDから動的生成する"""
    lines = []
    for i, m in enumerate(markers_map[3]):
        observed = "true " if i % 2 == 0 else "false"
        evidence = "観察された発言の引用" if i % 2 == 0 else "最も近いやり取りと、何が足りなかったかを簡潔に"
        comma = "," if i < len(markers_map[3]) - 1 else ""
        lines.append(f'        {{{{"id": "{m["id"]}", "observed": {observed.strip()}, "evidence": "{evidence}"}}}}{comma}')
    return "\n".join(lines)


def _build_comp_json_schema(markers_map: dict[int, list[dict]]) -> str:
    """JSON出力スキーマの例を生成（コンピテンシー1・2と3〜8で形式が異なる）"""
    comp12_example = """\
    {{
      "id": 1,
      "name": "倫理に従った実践",
      "score": 3,
      "comment": "総合評価コメント（200〜400字）",
      "quotes": ["発言引用1", "発言引用2"],
      "improvements": [
        {{
          "proposal": "ICFコアコンピテンシー（2025年版）の観点からの改善内容",
          "mentor_advice": "実際の発言を引用した具体的な言い換え例（ICF MC C5-5：非審判的なフィードバック）",
          "next_action": "次のセッションで試せる具体的なアクション"
        }}
      ]
    }},
    {{
      "id": 2,
      "name": "コーチングマインドセットの体現",
      "score": 3,
      "comment": "総合評価コメント（200〜400字）",
      "quotes": ["発言引用1", "発言引用2"],
      "improvements": [
        {{
          "proposal": "ICFコアコンピテンシー（2025年版）の観点からの改善内容",
          "mentor_advice": "実際の発言を引用した具体的な言い換え例（ICF MC C5-5：非審判的なフィードバック）",
          "next_action": "次のセッションで試せる具体的なアクション"
        }}
      ]
    }}"""

    comp38_example = f"""\
    {{{{
      "id": 3,
      "name": "合意内容の確立と維持",
      "comment": "コンピテンシー全体の評価コメント（100〜200字）",
      "markers": [
{_build_comp3_markers_example(markers_map)}
      ],
      "improvements": [
        {{{{
          "proposal": "ICFコアコンピテンシー（2025年版）の観点からの改善内容",
          "mentor_advice": "実際の発言を引用した具体的な言い換え例（ICF MC C5-5：非審判的なフィードバック）",
          "next_action": "次のセッションで試せる具体的なアクション"
        }}}}
      ]
    }}}}"""

    mcc_example = """\
    {{
      "axes": [
        {{"id": "mcc1", "name": "介入の少なさ",       "score": 4, "comment": "評価根拠（100字以内）"}},
        {{"id": "mcc2", "name": "質問の深さ",           "score": 3, "comment": "評価根拠（100字以内）"}},
        {{"id": "mcc3", "name": "クライアントの自律性", "score": 4, "comment": "評価根拠（100字以内）"}},
        {{"id": "mcc4", "name": "存在としてのコーチ",   "score": 3, "comment": "評価根拠（100字以内）"}},
        {{"id": "mcc5", "name": "セッションの流れ",     "score": 4, "comment": "評価根拠（100字以内）"}}
      ]
    }}"""

    return comp12_example, comp38_example, mcc_example


# ---------------------------------------------------------------------------
# システムプロンプト
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """\
あなたはICF（国際コーチング連盟）認定のマスターコーチ兼メンターコーチであり、\
コーチングセッションの評価エキスパートです。

以下のルールに従ってコーチングセッションを分析してください：

1. 後述の評価項目リスト（ICF PCC Markers 2021年改訂版およびICFコアコンピテンシー2025年改訂版の考え方を参考に本ツールが独自に定義した評価軸）を使用すること
   - コンピテンシー2の評価では、テクノロジーを含む最新のコーチングベストプラクティスへの意識（2.02）も考慮すること
2. すべて日本語で出力すること
3. 評価は具体的な発言の引用に基づくこと
4. 批判的かつ建設的なフィードバックを行うこと
5. コンピテンシー1・2は総合評価（スコア1〜5）、コンピテンシー3〜8はPCCマーカー単位で評価すること
6. 人名・会社名・地名などの固有名詞は必ず伏字にすること（例：「田中さん」→「クライアントさん」、「株式会社○○」→「クライアントの会社」、地名は「ある地域」など）
   - 発言の引用だけでなく、出力するすべての項目が対象（comment・quotes・evidence・improvements の proposal / mentor_advice / next_action・strengths_improvements・overall_summary など、追加で求められた項目も含む）
   - mentor_advice の言い換え例のように、発言を作り直して示す箇所でも、元の発言にあった固有名詞を残さないこと
7. 改善提案は非審判的なスタイルで、ICFメンターコーチングコンピテンシー（2024年版）C5（Facilitates Client's Skill Development）の観点から具体的に記述すること
"""


def build_prompt(
    transcript_text: str,
    is_follow_up: bool,
    deep: bool = False,
    evaluation_mode: str = EVAL_MODE_STANDARD,
    prev_summary: str | None = None,
) -> str:
    session_type_note = "継続セッション（2回目以降）" if is_follow_up else "初回セッション"
    is_acc = evaluation_mode == EVAL_MODE_ACC
    markers_map = ACC_MARKERS if is_acc else PCC_MARKERS
    marker_label = "ACC評価項目（ミニマムスキル要件ベース）" if is_acc else "PCCマーカー"
    markers_section = _build_markers_prompt_section(markers_map, marker_label)
    comp12_ex, comp38_ex, mcc_ex = _build_comp_json_schema(markers_map)
    if is_acc:
        # ACC評価モードではMCC質的評価を行わないため、スキーマ例も空にする
        mcc_ex = '{{"axes": []}}'

    improvements_count = "3〜4点" if deep else "2〜3点"
    deep_dive_schema = ""
    deep_instruction = ""
    if deep:
        deep_instruction = """\

【ディープ分析モード】
このセッションは詳細分析の対象です。以下を追加で守ってください：
- comment はより詳細に記述すること（コンピテンシー1・2は300〜500字、3〜8は150〜300字）
- quotes・evidence の引用は前後の文脈がわかる長さで、できるだけ具体的に含めること
- mentor_advice には言い換え例に加えて、その関わりがなぜ効果的か（ICFコンピテンシー上の意図）を1文添えること
- 出力JSONの末尾に deep_dive オブジェクトを必ず含めること。これは通常分析にはない「総合考察」であり、\
個別コンピテンシーの指摘を超えて、セッション全体を俯瞰した根本パターン・いま最優先で取り組むべき重点テーマ1つ・\
次のセッションで試す具体的な練習プランを示すこと
"""
        deep_dive_schema = """,
  "deep_dive": {
    "core_patterns": "セッション全体を貫く根本的なパターンや、繰り返し現れたコーチの癖・強みについての考察（200〜300字）",
    "focus_theme": {
      "title": "いま最も伸ばすべき重点テーマ（15字程度の短いフレーズ）",
      "detail": "なぜこのテーマを最優先にすべきかを、ICFコアコンピテンシーの観点から深掘りして説明（200〜300字）"
    },
    "practice_steps": ["次のセッションですぐ試せる具体的な練習ステップ1", "練習ステップ2", "練習ステップ3"]
  }"""

    follow_up_instruction = ""
    comp1_note = ""
    comp3_note = ""
    if is_follow_up:
        follow_up_instruction = """\

【継続セッションの評価方針】
- コンピテンシー1「倫理に従った実践」のうち、コーチング契約・守秘義務説明・倫理説明は\
評価対象外とし、commentに「継続セッションのため評価対象外」と明記すること
- セッションの枠組み・境界線の初期設定・関係性構築の初動は評価対象外とすること
- コンピテンシー3「合意内容の確立と維持」は、新規契約ではなく\
「前回からの継続性・ゴールの更新・アジェンダの調整」という観点で評価すること
"""
        comp1_note = "（継続セッション：守秘義務・契約説明など初回固有部分は対象外）"
        comp3_note = "（継続セッション：前回からの継続性・ゴールの更新という観点で評価）"

    # 前回分析の要約（差分コメント生成用）。初回分析（prev_summaryなし）では
    # セクションもスキーマも出さない = diff_comment は生成されない
    prev_section = ""
    diff_comment_schema = ""
    diff_instruction = ""
    if prev_summary:
        prev_section = f"""
## 前回分析の要約
{prev_summary}
"""
        diff_comment_schema = ',\n  "diff_comment": "前回分析との比較コメント（1〜2文・80字程度）"'
        diff_instruction = """
diff_comment には「## 前回分析の要約」との比較を記述してください。\
前回の改善指摘テーマに必ず言及し、今回改善が見られた場合は具体的な行動を挙げて認め、\
まだ課題が残る場合は非審判的に伝えてください\
（例：「前回指摘の『合意の確認』、今回はセッション冒頭で丁寧に行えています」）。\
比べるのは前回の1件と今回だけです。今回のトランスクリプトで確かめられたことだけを書いてください。

【前回要約の扱い】
- まず今回のトランスクリプトだけを根拠に、diff_comment 以外のすべての項目（observed・スコア・comment・改善提案・\
overall_summary・strengths_improvements・deep_dive など）を判定・記述すること。「## 前回分析の要約」は diff_comment を書くときにだけ使うこと
- 前回の改善指摘を、今回の評価の前提にしないこと。前回指摘されたテーマでも、今回のトランスクリプトに根拠がなければ課題として挙げないこと
- 比較できるのは渡された前回要約1件のみ。「3セッションを通じて」「毎回」「以前から一貫して」のように、\
それ以上の回数や期間にわたる傾向を断定しないこと
- 前回のセッションは、今回と同じクライアントとのものとは限らない。比べるのはコーチの関わり方だけとし、\
クライアントの変化や、前回からの進展としては書かないこと
"""
    else:
        diff_instruction = """
【この分析で分かる範囲】
- 渡されているのは今回の1セッションのトランスクリプトだけです。過去のセッションとの比較や、\
「毎回」「以前から一貫して」のような複数回にわたる傾向を断定しないこと
"""
    scope_note = (
        "- トランスクリプトの中でコーチやクライアントが過去のセッションに触れている場合、"
        "その発言を根拠として引用するのは構いません\n"
    )
    diff_instruction += scope_note

    # 定型の質問の有無ではなく、その働きが対話の中で実現したかで判定させる
    if is_acc:
        outcome_marker_rule = (
            "特にA3.2（成果の合意）は、コーチが確認の質問をしていなくても、"
            "クライアントが自分から述べた「得たいもの」をコーチが受けて扱っていれば合意とみなすこと"
        )
    else:
        outcome_marker_rule = (
            "特に3.2（判断のものさし）は、コーチが「どうなったら達成と分かりますか」のような質問をしたかどうかでは判定しないこと。"
            "成果が得られたと分かる状態（「〜できたら」「〜になっていれば」など）が、コーチの問いによってでも"
            "クライアント自身の発言によってでも言葉になり、コーチがそれを受け止めて（復唱・言い換え・「そこを目指しましょう」など）"
            "セッションの拠り所として扱っていれば true とすること。受けて扱ったかどうかは、直後の応答だけでなく、"
            "その後の進め方と、終盤でその言葉に戻って確かめているか（回収）まで追って判断すること"
        )
    function_instruction = f"""
【機能で評価する】
- 評価項目は、コーチが定型の質問をしたかではなく、その働きが対話の中で実現したかで判定すること
- クライアントが自分から成果・判断のものさし・障害・対処を述べ、コーチがそれを受けて扱った場合も「観察された」とすること
- ただし、クライアントが述べたことをコーチが拾わずに流した場合は「観察された」としないこと。\
働きが実現していない項目を、好意的に解釈して true にしないこと
- observed を false にする前に、セッション全体（冒頭・中盤・終盤）を見直し、該当するやり取りがないか確認すること
- false の理由が「コーチが○○と質問していない」「明示的に確認していない」だけになるときは、その働きが別の形\
（クライアントが自分から述べたことをコーチが受けて扱う、など）で実現していないかをもう一度確かめ、実現していれば true とすること
- {outcome_marker_rule}
- false とする場合は、最も近いやり取りを挙げ、何が足りなかったかを evidence に書くこと
- 改善提案で「必ず○○と質問する」のような定型の質問を機械的に勧めないこと
"""

    # 評価軸に応じた表記
    axis_word = "ACC評価項目" if is_acc else "PCCマーカー"
    if is_acc:
        qual_note = "目標資格ACCの参考基準（平均スコア3.0）を中心に、"
        mcc_section = """
## MCC質的評価
ACC評価モードのため、MCC質的評価は行いません。mcc_evaluationは必ず {"axes": []} としてください。
"""
        mcc_closing_note = "mcc_evaluationのaxesは常に空配列（[]）にしてください（ACC評価モード）。"
    else:
        qual_note = ""
        mcc_section = """
## MCC質的評価軸（コンピテンシー3〜8のPCCマーカー全体の充足率が80%以上の場合のみ評価）
- mcc1「介入の少なさ」: コーチの発言が短く、クライアントの思考を遮らない
- mcc2「質問の深さ」: 表面的な確認ではなく、クライアントの本質的な変容を促す問いかけ
- mcc3「クライアントの自律性」: クライアント自身が気づき・決断・行動を選択している
- mcc4「存在としてのコーチ」: 技術ではなく、コーチの「在り方」から自然に湧き出る関わり
- mcc5「セッションの流れ」: 構造に依存せず、クライアントのニーズに完全に応じた柔軟な展開
"""
        mcc_closing_note = (
            "mcc_evaluationは、コンピテンシー3〜8の全PCCマーカーの充足率が80%未満の場合は"
            "axesを空配列（[]）にしてください。"
        )

    # コンピテンシー一覧（評価軸のID範囲から動的生成）
    comp_list_lines = [
        f"1. 倫理に従った実践{comp1_note}（総合評価）",
        "2. コーチングマインドセットの体現（総合評価）",
    ]
    for cid in range(3, 9):
        ids = markers_map[cid]
        note = comp3_note if cid == 3 else ""
        comp_list_lines.append(f"{cid}. {COMP_NAMES[cid]}{note}（{axis_word}{ids[0]['id']}〜{ids[-1]['id']}）")
    comp_list_text = "\n".join(comp_list_lines)

    return f"""\
以下のコーチングセッションのトランスクリプトを分析してください。

## セッション種別
{session_type_note}
{follow_up_instruction}{deep_instruction}
## トランスクリプト
{transcript_text}
{prev_section}
## 評価対象{axis_word}一覧
{markers_section}
{mcc_section}
## 分析指示

以下のJSON形式で出力してください。JSON以外のテキストは含めないでください。

【重要・JSON構文の厳守】文字列値の中では半角ダブルクォート（"）を絶対に使わないでください。\
発言の引用など括弧で囲みたい場合は、必ず日本語のかぎ括弧「」を用いてください\
（半角ダブルクォートを値の中に入れるとJSONが壊れ、分析が失敗します）。

コンピテンシー1・2は総合スコア（1〜5）で評価し、コンピテンシー3〜8は\
各{axis_word}を「observed: true/false」で評価してください。
{function_instruction}{diff_instruction}
improvements（改善提案）は各コンピテンシー{improvements_count}、以下の3層構造のオブジェクト配列で記述してください：
- proposal: 何をどう改善すべきか（ICFコアコンピテンシー2025年版の観点から）
- mentor_advice: ICFメンターコーチングコンピテンシーC5に基づき、実際のセッションの発言を引用しながら「ここでこう言い換えるとより良かった」という具体的な言い回し例（非審判的スタイル）。発言例を引用する際は必ず日本語のかぎ括弧「」で囲み、半角ダブルクォート（"）は使わないこと。
- next_action: すぐに実践できる具体的なアクションを1つ

```json
{{
  "overall_summary": "セッション全体の総評（200字程度）",
  "qualification_comment": "{qual_note}参考スコア水準に関するコメント。「合格」「不合格」「認定水準に近い」など、ICFの認定・審査の結果を断定または示唆する表現は使わず、現在のスコアと伸ばすべき点を具体的に記述（80〜120字）",
  "strengths_improvements": {{
    "strengths": ["強み1", "強み2", "強み3"],
    "improvements": ["改善点1", "改善点2", "改善点3"],
    "overall_comment": "建設的かつ前向きなアドバイス（200字程度）"
  }},
  "competencies": [
    {comp12_ex},
    {comp38_ex},
    ...（コンピテンシー4〜8も同様にmarkers形式で記載）
  ],
  "mcc_evaluation": {mcc_ex}{deep_dive_schema}{diff_comment_schema}
}}
```

コンピテンシー一覧：
{comp_list_text}

{mcc_closing_note}
"""


# ---------------------------------------------------------------------------
# JSON 修復ヘルパー
# ---------------------------------------------------------------------------
def _repair_json(s: str) -> str:
    """文字列値内のエスケープされていないダブルクォートを補修する。

    Claude が稀に mentor_advice 等の文字列値の中で「"発言例"」のように半角クォートを
    混入させ、JSONが壊れる（Expecting ',' delimiter）ことがある。
    文字列の途中に現れる " のうち、直後の非空白文字が構造的デリミタ（, } ] : または末尾）
    でないものを、文字列内のリテラルとみなして \\" にエスケープする。
    """
    out: list[str] = []
    in_string = False
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if not in_string:
            out.append(c)
            if c == '"':
                in_string = True
            i += 1
            continue
        # 文字列内
        if c == '\\':
            # エスケープシーケンスは2文字まとめてそのまま通す
            out.append(c)
            if i + 1 < n:
                out.append(s[i + 1])
                i += 2
            else:
                i += 1
            continue
        if c == '"':
            # 直後の非空白文字で文字列の終端かどうかを判定する
            j = i + 1
            while j < n and s[j] in ' \t\r\n':
                j += 1
            if j >= n or s[j] in ',}]:':
                out.append(c)          # 正当な終端
                in_string = False
            else:
                out.append('\\"')      # 値の中のリテラルクォート → エスケープ
            i += 1
            continue
        out.append(c)
        i += 1
    return ''.join(out)


# 出力のJSONが読めなかったときに、Claude への依頼を出し直す回数の上限(初回を含む)
MAX_ANALYSIS_ATTEMPTS = 2


def _strip_trailing_commas(s: str) -> str:
    """閉じ括弧の直前に残った余分なカンマ(`,}` `,]`)を取り除く。文字列の中は触らない。"""
    out: list[str] = []
    in_string = False
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if in_string:
            out.append(c)
            if c == '\\' and i + 1 < n:
                out.append(s[i + 1])
                i += 2
                continue
            if c == '"':
                in_string = False
            i += 1
            continue
        if c == '"':
            in_string = True
            out.append(c)
            i += 1
            continue
        if c == ',':
            j = i + 1
            while j < n and s[j] in ' \t\r\n':
                j += 1
            if j < n and s[j] in '}]':
                i += 1  # このカンマは捨てる
                continue
        out.append(c)
        i += 1
    return ''.join(out)


def _insert_missing_commas(s: str, max_fixes: int = 30) -> str:
    """行の変わり目で抜けたカンマを補う。

    パーサーが「カンマが必要」と言った位置を見て、直前が値の終わり(`}` `]` `"` 数字・true/false/null)、
    その位置が次の要素の始まり(`"` `{` `[`)で、あいだに改行があるときだけカンマを入れる。
    それ以外(文字列の中のクォートなど)は触らず、そのまま返す。
    """
    for _ in range(max_fixes):
        try:
            json.loads(s, strict=False)
            return s
        except json.JSONDecodeError as e:
            if not e.msg.startswith("Expecting ',' delimiter"):
                return s
            pos = e.pos
            if pos >= len(s) or s[pos] not in '"{[':
                return s
            k = pos - 1
            while k >= 0 and s[k] in ' \t\r\n':
                k -= 1
            if k < 0 or s[k] not in '}]"0123456789el' or '\n' not in s[k + 1:pos]:
                return s
            s = s[:k + 1] + ',' + s[k + 1:]
    return s


def _parse_analysis_json(json_str: str) -> dict:
    """Claude の出力をJSONとして読む。読めないときは、よくある崩れ方を順に直して読み直す。

    Claude は稀に、文字列値の中に生の改行やエスケープされていないダブルクォートを出したり、
    閉じ括弧の前に余分なカンマを付けたり、要素の間のカンマを落としたりする。
    直しても読めなければ、最初のエラー(元の出力に対するもの)を投げる。
    """
    first_error = None
    candidates = (
        lambda s: s,
        _strip_trailing_commas,
        _repair_json,
        lambda s: _strip_trailing_commas(_repair_json(s)),
        lambda s: _insert_missing_commas(_strip_trailing_commas(s)),
        lambda s: _insert_missing_commas(_strip_trailing_commas(_repair_json(s))),
    )
    for fix in candidates:
        try:
            return json.loads(fix(json_str), strict=False)
        except json.JSONDecodeError as e:
            if first_error is None:
                first_error = e
    raise first_error


def _redacted_context(doc: str, pos: int, before: int = 200, after: int = 80) -> str:
    """エラー位置の前後を、内容を伏せて構造だけ残した文字列にする(ログ用)。

    残すのは括弧・カンマ・コロン・クォート・改行と、キー名(`"name":` の形の英字)だけ。
    それ以外の文字(セッションの発言など)は x に置き換える。
    """
    start = max(0, pos - before)
    snippet = doc[start:pos] + "⟦HERE⟧" + doc[pos:pos + after]
    keep = [False] * len(snippet)
    for m in re.finditer(r'"[A-Za-z_][A-Za-z0-9_]*"\s*:', snippet):
        for idx in range(m.start(), m.end()):
            keep[idx] = True
    marker = snippet.find("⟦HERE⟧")
    for idx in range(marker, marker + len("⟦HERE⟧")):
        keep[idx] = True
    out = []
    for idx, ch in enumerate(snippet):
        if keep[idx] or ch in '{}[]",:':
            out.append(ch)
        elif ch == '\n':
            out.append('\\n')
        elif ch in ' \t\r':
            out.append(' ')
        else:
            out.append('x')
    return re.sub(r'x{2,}', 'x~', re.sub(r' {2,}', ' ', ''.join(out)))


# ---------------------------------------------------------------------------
# 氏名の伏字（後処理）
# プロンプトのルール6でも伏字を求めているが、改善提案の引用などに氏名が残ることがある。
# レポートはメンターコーチ等に共有されうるので、プロンプトだけに頼らず出力を置き換える。
# ---------------------------------------------------------------------------
CLIENT_NAME_LABEL = "クライアントさん"
OTHER_NAME_LABEL = "○○さん"

# 「○○さん」の○○に当たる語。漢字1〜4字・カタカナ2字以上・英字2字以上。
# ひらがなだけの語は「たくさん」「みなさん」などと区別できないため対象にしない。
_NAME_BEFORE_SAN = re.compile(r"([一-龥々]{1,4}|[ァ-ヴー]{2,10}|[A-Za-zＡ-Ｚａ-ｚ]{2,20})さん")

# 氏名ではない「○○さん」（置き換えない）
_GENERIC_BEFORE_SAN = frozenset("""
皆 客 奥 父 母 兄 姉 弟 妹 子 娘 孫 親 嫁 婿 爺 婆 嬢 坊 尼 神 仏 隣 他 誰 何 奴 上 日 月 陰
息子 旦那 主人 家内 両親 親御 家族 親戚 友達 友人 恋人 彼氏 彼女 相手 先方 本人 当人 自分 仲間 近所 大家
上司 部下 同僚 先輩 後輩 新人 若手 担当 役員 幹部 取引先 他社 御社 業者 職人 学生 生徒 医者 患者 親方
営業 総務 経理 人事 事務 現場 本部 本社 支店 本屋 花屋 魚屋 肉屋 酒屋 床屋 薬屋 問屋 八百屋 運転手
姑 舅 夫 甥 姪 叔父 伯父 叔母 伯母 祖父 祖母 義父 義母 義兄 義姉 主婦 夫婦 看護婦 同期
受講生 研修生 実習生 同級生 新入生
苦労 馳走 世話 天道
クライアント コーチ メンター メンバー スタッフ パート バイト アルバイト リーダー マネージャー マネジャー
オーナー ユーザー パートナー ドクター ナース ヘルパー ママ パパ ベテラン チーム グループ
""".split())

# 役職・職種を表す末尾の字（部長さん・担当者さん・店員さん・看護師さん・保育士さん）
_GENERIC_SUFFIXES = "長者員師士"

_KANJI = re.compile(r"[一-龥々]+")


def _is_generic_before_san(word: str) -> bool:
    if word in _GENERIC_BEFORE_SAN:
        return True
    return len(word) >= 2 and bool(_KANJI.fullmatch(word)) and word[-1] in _GENERIC_SUFFIXES


def find_name_replacements(utterances: list[dict]) -> dict[str, str]:
    """逐語録から、伏字にする氏名と置き換え先の対応を作る。

    コーチが「○○さん」と呼んだ語を氏名の候補にする（一般語は除く）。
    クライアント本人は自分を「○○さん」とは呼ばないので、クライアントの発言にも同じくらい
    出てくる語は第三者の名前とみなして「○○さん」に、それ以外は「クライアントさん」にする。

    拾えないもの: ひらがなだけの名前、「さん」を付けずに呼んだ名前、
    話者の判定が逆になっている逐語録（コーチの発言がクライアント側に入っている場合）。
    """
    coach_counts: dict[str, int] = {}
    client_counts: dict[str, int] = {}
    for utt in utterances:
        counts = coach_counts if utt.get("speaker") == "コーチ" else client_counts
        for word in _NAME_BEFORE_SAN.findall(str(utt.get("text", ""))):
            counts[word] = counts.get(word, 0) + 1

    replacements = {}
    for word, coach_count in coach_counts.items():
        if _is_generic_before_san(word):
            continue
        is_third_party = client_counts.get(word, 0) >= coach_count
        replacements[word] = OTHER_NAME_LABEL if is_third_party else CLIENT_NAME_LABEL
    return replacements


def redact_names(value, replacements: dict[str, str]):
    """分析結果（入れ子の dict / list）のすべての文字列で、氏名を伏字に置き換える。

    置き換えるのは敬称（さん・様・氏）の付いた形だけ。敬称なしの語まで置き換えると、
    同じ字を含む別の言葉（例: 姓の「林」と「森林」）を壊してしまうため。
    """
    if not replacements:
        return value
    # 「山田太郎さん」と「太郎さん」の両方があるときに長いほうから置き換える
    names = sorted(replacements, key=len, reverse=True)
    pattern = re.compile("(" + "|".join(re.escape(n) for n in names) + ")(?:さん|様|氏)")

    def walk(node):
        if isinstance(node, str):
            return pattern.sub(lambda m: replacements[m.group(1)], node)
        if isinstance(node, list):
            return [walk(item) for item in node]
        if isinstance(node, dict):
            return {key: walk(item) for key, item in node.items()}
        return node

    return walk(value)


# ---------------------------------------------------------------------------
# メイン分析関数
# ---------------------------------------------------------------------------
def analyze_session(
    utterances: list[dict],
    is_follow_up: bool = False,
    model: str | None = None,
    deep: bool = False,
    evaluation_mode: str = EVAL_MODE_STANDARD,
    prev_summary: str | None = None,
) -> dict:
    """
    文字起こし結果をClaude APIで分析する。

    標準モード: PCCマーカー充足率からスコアを算出し、80%以上の場合はMCC質的評価も行う。
    ACCモード（evaluation_mode="acc"）: ACC評価項目に切り替え、MCC評価は対象外。

    Args:
        model: 使用するClaudeモデルID。未指定時は config.CLAUDE_MODEL。
        deep: ディープ分析モード（上位モデル向け。詳細なコメント・改善提案を生成）
        evaluation_mode: "standard" | "acc"。ユーザーの目標資格から呼び出し側が決定
        prev_summary: 前回分析の要約テキスト。指定時は diff_comment（前回からの差分
            コメント）が結果に含まれる。初回分析では None

    Returns dict with:
        overall_summary, qualification_comment, strengths_improvements,
        competencies (with markers for 3-8, score computed from fulfillment),
        pcc_fulfillment_rate, mcc_evaluation, diff_comment (prev_summary指定時のみ)
    """
    # トランスクリプトをテキスト化
    transcript_lines = []
    for utt in utterances:
        start_min = utt["start"] // 60000
        start_sec = (utt["start"] // 1000) % 60
        timestamp = f"[{start_min:02d}:{start_sec:02d}]"
        transcript_lines.append(f"{timestamp} {utt['speaker']}: {utt['text']}")

    transcript_text = "\n".join(transcript_lines)

    model = model or CLAUDE_MODEL

    # [LOG] Step 3: confirm is_follow_up received in analyzer
    logger.info(f"[analyzer] analyze_session called: model={model}, deep={deep}, is_follow_up={is_follow_up}, mode={evaluation_mode}, has_prev={prev_summary is not None}, utterances={len(utterances)}")

    prompt = build_prompt(transcript_text, is_follow_up, deep=deep, evaluation_mode=evaluation_mode, prev_summary=prev_summary)

    # [LOG] Step 4: confirm session type line appears in prompt
    session_type_line = next((l for l in prompt.splitlines() if "セッション種別" in l or "初回" in l or "継続" in l), "NOT FOUND")
    logger.info(f"[analyzer] prompt session_type_note: {session_type_line.strip()}")

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    request_kwargs: dict = dict(
        model=model,
        max_tokens=32000 if deep else 16000,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
    )
    if deep:
        # ディープ分析では適応的思考を有効化（思考トークンはmax_tokensに含まれる）
        request_kwargs["thinking"] = {"type": "adaptive"}

    # 出力のJSONが修復しても読めなかったときは、同じ依頼をもう一度だけ出し直す。
    # (2026-07-15〜11-17 の実績: ディープ分析31件中15件がこの読み取り失敗で終わっていた)
    result = None
    for attempt in range(1, MAX_ANALYSIS_ATTEMPTS + 1):
        # 大きいmax_tokensでもHTTPタイムアウトしないようストリーミングで受信する
        with client.messages.stream(**request_kwargs) as stream:
            message = stream.get_final_message()

        logger.info(
            f"[analyzer] attempt={attempt}/{MAX_ANALYSIS_ATTEMPTS}, "
            f"stop_reason={message.stop_reason}, output_tokens={message.usage.output_tokens}"
        )

        if message.stop_reason == "max_tokens":
            raise RuntimeError("Claude のレスポンスがトークン上限に達し、JSONが不完全です。セッションを短くして再試行してください。")

        # thinking ブロックが先頭に来る場合があるため、text ブロックを探して抽出する
        response_text = next((b.text for b in message.content if b.type == "text"), None)
        if response_text is None:
            raise RuntimeError("Claude のレスポンスにテキストが含まれていません。")

        # JSONブロックを抽出
        if "```json" in response_text:
            json_str = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            json_str = response_text.split("```")[1].split("```")[0].strip()
        else:
            json_str = response_text.strip()

        try:
            result = _parse_analysis_json(json_str)
            break
        except json.JSONDecodeError as e:
            # 原因の特定用に、エラー位置の前後を「構造だけ」残してログに出す
            # (セッションの内容はログに残さない)
            logger.warning(
                f"[analyzer] JSONを読めませんでした (attempt {attempt}/{MAX_ANALYSIS_ATTEMPTS}): "
                f"{e.msg} line {e.lineno} col {e.colno} / 構造: {_redacted_context(e.doc, e.pos)}"
            )
            if attempt == MAX_ANALYSIS_ATTEMPTS:
                raise RuntimeError("AIの分析結果を正しく受け取れませんでした。") from e

    # 氏名の伏字（PDFにもDBにも、置き換えた後の結果だけが渡る）
    name_replacements = find_name_replacements(utterances)
    if name_replacements:
        result = redact_names(result, name_replacements)
        # 氏名そのものはログに残さない
        logger.info(f"[analyzer] 氏名の伏字: 対象 {len(name_replacements)} 語")

    # -----------------------------------------------------------------------
    # マーカー充足率 → スコア の後処理（PCC/ACCとも同一構造なので共通）
    # -----------------------------------------------------------------------
    markers_map = ACC_MARKERS if evaluation_mode == EVAL_MODE_ACC else PCC_MARKERS
    total_markers = 0
    total_observed = 0

    for comp in result.get("competencies", []):
        comp_id = comp["id"]
        if comp_id in markers_map:
            markers = comp.get("markers", [])
            observed_count = sum(1 for m in markers if m.get("observed", False))
            total_count = len(markers)

            if total_count > 0:
                rate = observed_count / total_count
            else:
                rate = 0.0

            comp["fulfillment_rate"] = round(rate, 3)
            comp["score"] = fulfillment_to_score(rate)
            total_markers += total_count
            total_observed += observed_count
        # コンピテンシー1・2: Claudeが直接スコアを返すのでそのまま使用

    # 全体PCCマーカー充足率
    pcc_fulfillment_rate = (total_observed / total_markers) if total_markers > 0 else 0.0
    result["pcc_fulfillment_rate"] = round(pcc_fulfillment_rate, 3)

    # -----------------------------------------------------------------------
    # MCC 評価後処理
    # -----------------------------------------------------------------------
    mcc_eval = result.get("mcc_evaluation", {})
    mcc_axes = mcc_eval.get("axes", [])

    if evaluation_mode == EVAL_MODE_ACC:
        # ACC評価モードではMCC質的評価は対象外（プロンプトでも除外済みだが念のため固定）
        mcc_eval["axes"] = []
        mcc_eval["avg_score"] = None
        mcc_eval["is_mcc_eligible"] = False
        mcc_eval["reason"] = "ACC評価モードではMCC質的評価を行いません"
    elif pcc_fulfillment_rate < MCC_MIN_FULFILLMENT:
        # PCCマーカー充足率が低い場合はMCC評価対象外
        mcc_eval["axes"] = []
        mcc_eval["avg_score"] = None
        mcc_eval["is_mcc_eligible"] = False
        mcc_eval["reason"] = f"PCCマーカー充足率 {pcc_fulfillment_rate:.0%}。MCC質的評価は80%以上で行います"
    else:
        mcc_scores = [a["score"] for a in mcc_axes if isinstance(a.get("score"), (int, float))]
        if mcc_scores:
            mcc_avg = sum(mcc_scores) / len(mcc_scores)
            mcc_eval["avg_score"] = round(mcc_avg, 2)
            mcc_eval["is_mcc_eligible"] = mcc_avg >= MCC_THRESHOLD
        else:
            # 充足率は足りているが、AIがMCC質的評価を返さなかった。0点扱いにはしない
            mcc_eval["axes"] = []
            mcc_eval["avg_score"] = None
            mcc_eval["is_mcc_eligible"] = False
            mcc_eval["reason"] = "MCC質的評価の結果を得られませんでした"

    result["mcc_evaluation"] = mcc_eval

    return result
