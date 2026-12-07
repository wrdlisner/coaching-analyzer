"""未分析の人へのご案内メール(R1・R2・E1・E2)の文面

文面の元: coachmark-first-analysis-emails-draft.md
**下書き。航平の確認が済むまで本番で送らない**(送信のスイッチは reminder_service.py 参照)。

体裁: 航平個人からの短い手紙。大きな見出し・絵文字・ボタンは付けない。
設定によって書けない一文は、その場で外すか言い換える:
  - 完了メールを送っていない(ANALYSIS_EMAILS_ENABLED が false) → 「メールでお知らせします」と書かない
  - 録音の準備ガイドが未公開(RECORDING_GUIDE_ENABLED が false) → ガイドの段落とリンクを外す
  - サンプルレポートを止めている(SAMPLE_REPORT_ENABLED が false) → サンプルの段落を外す
  - 返信先が未設定(REPLY_TO_EMAIL が空) → 「このメールに返信」を問い合わせ先の記載に差し替える
"""

import html
from typing import Optional

import email_utils

KIND_R1 = "first_analysis_d1"       # 登録翌日の案内(自動)
KIND_R2 = "first_analysis_d3"       # 登録3日後の案内(自動)
KIND_E1 = "reactivation_untried"    # 既存の未分析者への再案内(手動)
KIND_E2 = "reactivation_failed"     # 試したが結果が出なかった人への再案内(手動)

KIND_LABELS = {KIND_R1: "R1", KIND_R2: "R2", KIND_E1: "E1", KIND_E2: "E2"}

LETTER_FROM_NAME = "袖川航平(Coachmark)"

# 件名は下書きのA案。B案は下書きの文書を参照(航平が選ぶ)
SUBJECTS = {
    KIND_R1: "録音が1本あれば、最初の分析を試せます",
    KIND_R2: "最初の分析で止まりやすいところ",
    KIND_E1: "最初の分析がしやすくなりました",
    KIND_E2: "以前の分析が完了していなかった件のお詫び",
}

_SIGNATURE = "袖川航平\nCoachmark 開発・運営"


def _link(label: str, url: str) -> tuple:
    return ("link", label, url)


def _numbered(items: list) -> str:
    return "\n".join(f"{i}. {item}" for i, item in enumerate(items, start=1))


def _reply_or_contact(with_reply: str, without_reply: str, terms_url: str) -> str:
    """「このメールに返信」は、返信先を設定しているときだけ使う"""
    if email_utils.reply_to_address():
        return with_reply
    return f"{without_reply}\n{terms_url}"


def _blocks_r1(name: str, credits: int, bonus_credits: int, urls: dict) -> list:
    emails_on = email_utils.analysis_emails_enabled()
    blocks = [
        f"{name} さん",
        "Coachmarkを作っている袖川です。\nご登録ありがとうございます。",
        "最初の分析は、次の3つで終わります。",
        _numbered([
            "セッションの録音を1本用意する(mp3・m4a・mp4)",
            "ファイルをアップロードする",
            "完了のメールを待つ" if emails_on else "ダッシュボードでレポートを確認する",
        ]),
        "アップロードが終われば、ページを閉じても分析は続きます。\n"
        + ("レポートができたらメールでお知らせします。" if emails_on
           else "レポートができると、ダッシュボードに表示されます。"),
    ]
    if credits >= 1:
        blocks.append(f"登録特典の{bonus_credits}クレジットで、通常分析を{bonus_credits}回試せます。")
    blocks.append(_link("分析を始める", urls["analyze"]))
    if urls.get("guide"):
        blocks.append(
            "録音がまだ手元に無い方へ。\n"
            "クライアントへの伝え方の例と、Zoomなどでの録音の方法を1ページにまとめました。"
        )
        blocks.append(_link("録音の準備ガイド", urls["guide"]))
    if urls.get("sample"):
        blocks.append(
            "どんなレポートが届くのかを先に見たい方は、こちらをどうぞ。\n"
            "架空のセッションを分析したサンプルです。"
        )
        blocks.append(_link("サンプルレポート", urls["sample"]))
    blocks.append(_SIGNATURE)
    return blocks


def _blocks_r2(name: str, credits: int, bonus_credits: int, urls: dict) -> list:
    has_guide = bool(urls.get("guide"))
    blocks = [
        f"{name} さん",
        "袖川です。\n"
        "最初の分析の前で止まりやすいところを、3つ挙げます。\n"
        "当てはまるものがあれば、参考にしてください。",
        "・録音がまだ無い\n"
        "次のセッションで1本録れば足ります。\n"
        "Zoomなら、録画すると音声のみのファイル(m4a)も一緒に保存されます。",
        "・クライアントにどう伝えるか迷う\n"
        "「自分の関わり方を振り返るために録音したい」と目的を伝えるのが基本です。"
        + ("\n伝え方の例をガイドに載せています。" if has_guide else ""),
        "・うまく動くか不安\n"
        "アップロードの進み具合は画面で確認できます。\n"
        "エラーになった場合、消費したクレジットは自動で返却されます。",
    ]
    if has_guide:
        blocks.append(_link("録音の準備ガイド", urls["guide"]))
    blocks.append(_link("分析を始める", urls["analyze"]))
    blocks.append(_reply_or_contact(
        "使ってみて分からないことがあれば、このメールにそのまま返信してください。\n"
        "私が読んで返信します。",
        "使ってみて分からないことがあれば、利用規約に記載の連絡先までお知らせください。",
        urls["terms"],
    ))
    blocks.append("最初の分析についてのご案内は、これで最後です。")
    blocks.append(_SIGNATURE)
    return blocks


def _blocks_e1(name: str, credits: int, bonus_credits: int, urls: dict) -> list:
    emails_on = email_utils.analysis_emails_enabled()
    has_guide = bool(urls.get("guide"))
    changes = ["アップロードと分析の進み具合が、画面で分かるようになりました"]
    if emails_on:
        changes.append(
            "分析が完了すると、メールでお知らせするようになりました\n"
            "   (アップロードが終われば、ページを閉じても大丈夫です)"
        )
    else:
        changes.append(
            "アップロードが終われば、ページを閉じても大丈夫になりました\n"
            "   (結果はダッシュボードで確認できます)"
        )
    if has_guide:
        changes.append(
            "録音の準備ガイドを用意しました\n"
            "   (クライアントへの伝え方の例と、Zoomなどでの録音の方法)"
        )
    blocks = [
        f"{name} さん",
        "Coachmarkを作っている袖川です。\n以前ご登録いただき、ありがとうございます。",
        "登録したまま最初の分析に進んでいない方が多いと分かり、\n"
        f"使い始めの部分を見直しました。変えたのは{len(changes)}点です。",
        _numbered(changes),
    ]
    if has_guide:
        blocks.append(_link("録音の準備ガイド", urls["guide"]))
    if credits >= 1:
        blocks.append(
            f"登録時の{bonus_credits}クレジットは、そのまま残っています。\n"
            f"通常分析を{bonus_credits}回試せます。"
        )
    blocks.append(_link("分析を始める", urls["analyze"]))
    blocks.append(_reply_or_contact(
        "使いにくいところや分かりにくいところがあれば、\n"
        "このメールにそのまま返信して教えてください。今後の改善に使います。",
        "使いにくいところや分かりにくいところがあれば、\n"
        "利用規約に記載の連絡先まで教えてください。今後の改善に使います。",
        urls["terms"],
    ))
    blocks.append(_SIGNATURE)
    return blocks


def _blocks_e2(name: str, credits: int, bonus_credits: int, urls: dict, apology_credit: bool = False) -> list:
    """apology_credit: お詫びの1クレジットを付与した人(送信前の保有が0だった人)。残数の段落を差し替える"""
    emails_on = email_utils.analysis_emails_enabled()
    fixes = ["アップロードと分析の進み具合が、画面で分かるようになりました"]
    if emails_on:
        fixes.append("分析が完了したとき、失敗したときに、メールでお知らせするようになりました")
    else:
        fixes.append("分析の状況(分析中・完了・失敗)が、ダッシュボードで分かるようになりました")
    fixes.append("失敗した場合は、理由と再アップロードの方法を画面に表示するようになりました")
    blocks = [
        f"{name} さん",
        "Coachmarkを作っている袖川です。",
        "記録を確認したところ、以前アップロードいただいた分析が\n"
        "完了していませんでした。\n"
        "結果をお届けできず、その場でのご案内も無かったこと、お詫びします。",
        "同じことが起きても気づけるように、次の点を直しました。",
        _numbered(fixes),
        "もう一度試していただけるなら、こちらからお願いします。",
        _link("分析を始める", urls["analyze"]),
    ]
    if apology_credit:
        blocks.append("お詫びとして、1回分のクレジットを追加しました。")
    elif credits >= 1:
        blocks.append(f"クレジットは {credits} 回分残っています。")
    if urls.get("guide"):
        blocks.append(
            "アップロードのコツは、ガイドにまとめました。\n"
            "動画ではなく音声のみのファイルを使うと、速く確実です。"
        )
        blocks.append(_link("録音の準備ガイド", urls["guide"]))
    else:
        blocks.append("動画ではなく音声のみのファイル(m4a・mp3)を使うと、速く確実です。")
    blocks.append(_reply_or_contact(
        "うまくいかなかったときの状況を覚えていれば、\n"
        "このメールにそのまま返信して教えてください。原因の特定に使います。",
        "うまくいかなかったときの状況を覚えていれば、\n"
        "利用規約に記載の連絡先まで教えてください。原因の特定に使います。",
        urls["terms"],
    ))
    blocks.append(_SIGNATURE)
    return blocks


_BUILDERS = {KIND_R1: _blocks_r1, KIND_R2: _blocks_r2, KIND_E1: _blocks_e1, KIND_E2: _blocks_e2}


def _footer_text(unsubscribe_url: str, tokusho_url: str) -> str:
    return (
        "このメールは、Coachmarkにご登録いただいた方へお送りしています。\n"
        f"ご案内メールの配信停止はこちら: {unsubscribe_url}\n"
        "(配信を停止しても、分析完了などのお知らせは届きます)\n"
        "\n"
        f"運営: SODEKO / 特定商取引法に基づく表記: {tokusho_url}\n"
        "Coachmarkの分析はAIによる参考情報で、ICF公式の評価ではありません。"
        "資格の取得を保証するものではありません。"
    )


def _render_text(blocks: list, unsubscribe_url: str, tokusho_url: str) -> str:
    parts = []
    for block in blocks:
        if isinstance(block, tuple):
            _, label, url = block
            parts.append(f"{label}\n{url}")
        else:
            parts.append(block)
    return "\n\n".join(parts) + "\n\n-- \n" + _footer_text(unsubscribe_url, tokusho_url) + "\n"


def _render_html(blocks: list, unsubscribe_url: str, tokusho_url: str) -> str:
    def esc(text: str) -> str:
        return html.escape(text).replace("\n", "<br>")

    def anchor(label: str, url: str) -> str:
        return f'<a href="{html.escape(url, quote=True)}" style="color:#4a40b0;">{html.escape(label)}</a>'

    p_style = "margin:0 0 18px;"
    rows = []
    for block in blocks:
        if isinstance(block, tuple):
            _, label, url = block
            rows.append(f'  <p style="{p_style}">{anchor(label, url)}</p>')
        else:
            rows.append(f'  <p style="{p_style}">{esc(block)}</p>')
    body = "\n".join(rows)
    return f"""<!DOCTYPE html>
<html lang="ja">
<body style="margin:0; padding:24px 16px; background:#ffffff;">
<div style="max-width:600px; margin:0 auto; font-family:'Hiragino Sans','Noto Sans JP',sans-serif; font-size:15px; line-height:1.9; color:#222222;">
{body}
  <hr style="border:none; border-top:1px solid #dddddd; margin:28px 0 14px;">
  <p style="font-size:12px; line-height:1.8; color:#777777; margin:0 0 10px;">
    このメールは、Coachmarkにご登録いただいた方へお送りしています。<br>
    ご案内メールの配信停止は{anchor("こちら", unsubscribe_url)}<br>
    (配信を停止しても、分析完了などのお知らせは届きます)
  </p>
  <p style="font-size:12px; line-height:1.8; color:#777777; margin:0;">
    運営: SODEKO / {anchor("特定商取引法に基づく表記", tokusho_url)}<br>
    Coachmarkの分析はAIによる参考情報で、ICF公式の評価ではありません。資格の取得を保証するものではありません。
  </p>
</div>
</body>
</html>
"""


def build(
    kind: str, name: str, credits: int, bonus_credits: int, unsubscribe_url: str,
    apology_credit: bool = False,
) -> dict:
    """件名・テキスト・HTMLを組み立てる(送信はしない)。apology_credit は E2 だけが使う"""
    base = email_utils.frontend_url()
    urls = {
        "analyze": f"{base}/analyze",
        "terms": f"{base}/terms",
        "tokusho": f"{base}/tokusho",
        "guide": f"{base}/guide/recording" if email_utils.recording_guide_enabled() else None,
        "sample": f"{base}/sample-report" if email_utils.sample_report_enabled() else None,
    }
    extra = {"apology_credit": True} if kind == KIND_E2 and apology_credit else {}
    blocks = _BUILDERS[kind](name, credits, bonus_credits, urls, **extra)
    return {
        "subject": SUBJECTS[kind],
        "text": _render_text(blocks, unsubscribe_url, urls["tokusho"]),
        "html": _render_html(blocks, unsubscribe_url, urls["tokusho"]),
    }


def send(
    kind: str,
    to_email: str,
    name: str,
    credits: int,
    bonus_credits: int,
    unsubscribe_url: str,
    one_click_url: Optional[str] = None,
    apology_credit: bool = False,
) -> bool:
    """ご案内メールを1通送る。成功時 True。

    one_click_url: メールソフトの「配信停止」ボタンが直接POSTする先(APIのURL)。
    渡されなければ、配信停止ページのURLだけをヘッダーに入れる。
    apology_credit: E2 で、お詫びの1クレジットを付与した人のとき True。
    """
    mail = build(kind, name, credits, bonus_credits, unsubscribe_url, apology_credit=apology_credit)
    if one_click_url:
        headers = {
            "List-Unsubscribe": f"<{one_click_url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
    else:
        headers = {"List-Unsubscribe": f"<{unsubscribe_url}>"}
    return email_utils.send_email(
        to_email, mail["subject"], mail["html"], text=mail["text"],
        headers=headers, from_name=LETTER_FROM_NAME,
    )
