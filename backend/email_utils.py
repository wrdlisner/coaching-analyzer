"""メール送信ユーティリティ（Resend SDK）

Railway の環境変数に以下を設定してください：

  RESEND_API_KEY  - Resend の API キー（re_xxxxxxxx）
  FROM_EMAIL      - 送信元アドレス（デフォルト: onboarding@resend.dev）
  REPLY_TO_EMAIL  - 設定すると全メールの返信先になる(未設定なら返信先を付けない)
  ANALYSIS_EMAILS_ENABLED - true のときだけ、分析の完了・失敗メールを利用者に送る(既定 false)
  ADMIN_NOTIFY_EMAIL      - 分析失敗・不具合報告の運営通知の宛先(未設定なら送らない)
  RECORDING_GUIDE_ENABLED - true のとき、メールに録音の準備ガイドへのリンクを入れる(既定 false)
  SAMPLE_REPORT_ENABLED   - false のとき、メールにサンプルレポートへのリンクを入れない(既定 true)

ご案内メール(未分析の人へのリマインド。reminder_service.py):
  ONBOARDING_REMINDERS_ENABLED - true のときだけ、登録翌日・3日後の案内(R1・R2)を自動で送る(既定 false)
  REMINDER_SIGNUP_SINCE        - この日時(例 2026-12-05T00:00:00+09:00)以降に登録した人だけが自動送信の対象。
                                 未設定なら自動送信は動かない
  REACTIVATION_EMAILS_ENABLED  - true のときだけ、管理者が既存の未分析者への再案内(E1・E2)を送れる(既定 false)
  PASS_EXPIRY_EMAILS_ENABLED   - true のときだけ、期間パスの期限前メール(終了7日前)を自動で送る(既定 false)
  API_PUBLIC_URL               - このAPIの公開URL(例 https://api.coachmarks.com)。設定すると、メールソフトの
                                 「配信停止」ボタン(List-Unsubscribe-Post)が使えるようになる
"""

import html
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

import resend

logger = logging.getLogger(__name__)


def _resend_configured() -> bool:
    return bool(os.getenv("RESEND_API_KEY"))


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def frontend_url() -> str:
    """メールに載せるリンクの土台。FRONTEND_URL がカンマ区切りの場合は最初のURLを使う"""
    raw = os.environ.get("FRONTEND_URL", "http://localhost:3000")
    return raw.split(",")[0].strip().rstrip("/")


def reply_to_address() -> Optional[str]:
    return (os.getenv("REPLY_TO_EMAIL") or "").strip() or None


def analysis_emails_enabled() -> bool:
    """分析の完了・失敗メールを利用者に送れる状態か。

    画面の「完了したらメールでお知らせします」の表示もこの値に合わせる
    (送らないのに「お知らせします」と書かないため)。
    """
    return _resend_configured() and _env_flag("ANALYSIS_EMAILS_ENABLED", False)


def recording_guide_enabled() -> bool:
    return _env_flag("RECORDING_GUIDE_ENABLED", False)


def sample_report_enabled() -> bool:
    return _env_flag("SAMPLE_REPORT_ENABLED", True)


def onboarding_reminders_enabled() -> bool:
    """登録翌日・3日後の案内(R1・R2)を自動で送ってよいか"""
    return _resend_configured() and _env_flag("ONBOARDING_REMINDERS_ENABLED", False)


def reactivation_emails_enabled() -> bool:
    """既存の未分析者への再案内(E1・E2)を、管理者の操作で送ってよいか"""
    return _resend_configured() and _env_flag("REACTIVATION_EMAILS_ENABLED", False)


def pass_expiry_emails_enabled() -> bool:
    """期間パスの期限前メールを自動で送ってよいか(文面の確認が済んでから true にする)"""
    return _resend_configured() and _env_flag("PASS_EXPIRY_EMAILS_ENABLED", False)


def api_public_url() -> Optional[str]:
    return (os.getenv("API_PUBLIC_URL") or "").strip().rstrip("/") or None


def _from_address(from_name: Optional[str]) -> str:
    from_addr = os.getenv("FROM_EMAIL", "onboarding@resend.dev")
    # FROM_EMAIL が「表示名 <アドレス>」の形ならそのまま使う
    if from_name and "<" not in from_addr:
        return f"{from_name} <{from_addr}>"
    return from_addr


def send_email(
    to: str,
    subject: str,
    html_body: str,
    text: Optional[str] = None,
    reply_to: Optional[str] = None,
    headers: Optional[dict] = None,
    from_name: Optional[str] = None,
) -> bool:
    """Resend SDK でメールを送信する。成功時 True、スキップ/失敗時 False。

    text: プレーンテキスト版。reply_to を省略すると REPLY_TO_EMAIL(あれば)を使う。
    """
    if not _resend_configured():
        logger.info(f"RESEND_API_KEY未設定のためメール送信をスキップ: to={to}")
        return False

    resend.api_key = os.getenv("RESEND_API_KEY", "")

    params: dict = {
        "from": _from_address(from_name),
        "to": [to],
        "subject": subject,
        "html": html_body,
    }
    if text:
        params["text"] = text
    reply_to = reply_to or reply_to_address()
    if reply_to:
        params["reply_to"] = reply_to
    if headers:
        params["headers"] = headers

    try:
        resend.Emails.send(params)
        logger.info(f"メール送信成功: to={to}")
        return True
    except Exception as e:
        logger.error(f"メール送信失敗: to={to}, error={e}")
        return False


def send_password_reset_email(to_email: str, reset_url: str) -> bool:
    subject = "【Coachmark】パスワードリセットのご案内"
    html_body = f"""
<!DOCTYPE html>
<html lang="ja">
<body style="font-family: 'Hiragino Sans', 'Noto Sans JP', sans-serif; background:#f8f7f2; padding:32px 16px;">
  <div style="max-width:560px; margin:0 auto; background:#fff; border-radius:12px; padding:32px; box-shadow:0 2px 8px rgba(0,0,0,0.06);">
    <div style="text-align:center; margin-bottom:24px;">
      <div style="font-size:40px;">🔑</div>
      <h1 style="font-size:20px; font-weight:700; color:#1a1916; margin:12px 0 4px;">パスワードリセット</h1>
      <p style="font-size:14px; color:#706f68; margin:0;">Coachmark</p>
    </div>

    <p style="font-size:14px; color:#3a3935; line-height:1.8; margin:0 0 20px;">
      パスワードリセットのリクエストを受け付けました。<br>
      下のボタンから新しいパスワードを設定してください。
    </p>

    <div style="text-align:center; margin:0 0 24px;">
      <a href="{reset_url}"
         style="display:inline-block; background:#5B4FD6; color:#fff; font-size:14px; font-weight:600; padding:14px 32px; border-radius:8px; text-decoration:none;">
        パスワードを再設定する
      </a>
    </div>

    <div style="background:#fef9ec; border:1px solid #f5e5a0; border-radius:8px; padding:14px 18px; margin:0 0 24px;">
      <p style="font-size:12px; color:#8a7a20; margin:0; line-height:1.7;">
        ⚠️ このリンクは<strong>1時間</strong>で有効期限が切れます。<br>
        心当たりのない場合はこのメールを無視してください。アカウントへの変更はされません。
      </p>
    </div>

    <hr style="border:none; border-top:1px solid #e8e6df; margin:0 0 16px;">
    <p style="font-size:11px; color:#9c9b94; text-align:center; margin:0;">
      Coachmark — ICFコーチングセッション分析ツール
    </p>
  </div>
</body>
</html>
"""
    return send_email(to_email, subject, html_body)


def send_mentor_approved_email(to_email: str, display_name: str) -> bool:
    subject = "【Coachmark】メンターコーチとして承認されました"
    html_body = f"""
<!DOCTYPE html>
<html lang="ja">
<body style="font-family: 'Hiragino Sans', 'Noto Sans JP', sans-serif; background:#f8f7f2; padding:32px 16px;">
  <div style="max-width:560px; margin:0 auto; background:#fff; border-radius:12px; padding:32px; box-shadow:0 2px 8px rgba(0,0,0,0.06);">
    <div style="text-align:center; margin-bottom:24px;">
      <div style="font-size:40px;">🎉</div>
      <h1 style="font-size:20px; font-weight:700; color:#1a1916; margin:12px 0 4px;">おめでとうございます！</h1>
      <p style="font-size:14px; color:#706f68; margin:0;">メンターコーチとして承認されました</p>
    </div>

    <p style="font-size:14px; color:#3a3935; line-height:1.8; margin:0 0 20px;">
      {display_name} さん、<br>
      Coachmark のメンターコーチ審査が完了し、<strong>承認されました</strong>。
      プロフィールがメンター一覧に公開されます。
    </p>

    <div style="background:#f0faf6; border:1px solid #b8e8d6; border-radius:8px; padding:16px 20px; margin:0 0 24px;">
      <p style="font-size:13px; color:#1D9E75; font-weight:600; margin:0 0 8px;">次のステップ</p>
      <ul style="font-size:13px; color:#3a3935; line-height:1.8; margin:0; padding-left:18px;">
        <li>ダッシュボードにログインしてプロフィールを確認する</li>
        <li>プロフィール編集でコンテンツを最新の状態に保つ</li>
        <li>MCQガイドでさらなるスキルアップを目指す</li>
      </ul>
    </div>

    <div style="text-align:center;">
      <a href="{frontend_url()}/dashboard"
         style="display:inline-block; background:#5B4FD6; color:#fff; font-size:14px; font-weight:600; padding:12px 28px; border-radius:8px; text-decoration:none;">
        ダッシュボードへ →
      </a>
    </div>

    <hr style="border:none; border-top:1px solid #e8e6df; margin:28px 0 16px;">
    <p style="font-size:11px; color:#9c9b94; text-align:center; margin:0;">
      Coachmark — ICFコーチングセッション分析ツール
    </p>
  </div>
</body>
</html>
"""
    return send_email(to_email, subject, html_body)


def send_mentor_rejected_email(to_email: str, display_name: str) -> bool:
    subject = "【Coachmark】メンター登録審査の結果について"
    html_body = f"""
<!DOCTYPE html>
<html lang="ja">
<body style="font-family: 'Hiragino Sans', 'Noto Sans JP', sans-serif; background:#f8f7f2; padding:32px 16px;">
  <div style="max-width:560px; margin:0 auto; background:#fff; border-radius:12px; padding:32px; box-shadow:0 2px 8px rgba(0,0,0,0.06);">
    <h1 style="font-size:18px; font-weight:700; color:#1a1916; margin:0 0 16px;">メンター登録審査の結果</h1>
    <p style="font-size:14px; color:#3a3935; line-height:1.8; margin:0 0 16px;">
      {display_name} さん、<br>
      この度はメンターコーチへの登録申請をいただきありがとうございました。<br>
      誠に恐れ入りますが、今回は審査の結果、<strong>ご登録をお断り</strong>させていただくこととなりました。
    </p>
    <p style="font-size:13px; color:#706f68; line-height:1.8; margin:0 0 24px;">
      条件を満たした場合は改めてご申請いただくことが可能です。
      ご不明な点がございましたらお気軽にお問い合わせください。
    </p>
    <hr style="border:none; border-top:1px solid #e8e6df; margin:0 0 16px;">
    <p style="font-size:11px; color:#9c9b94; text-align:center; margin:0;">
      Coachmark — ICFコーチングセッション分析ツール
    </p>
  </div>
</body>
</html>
"""
    return send_email(to_email, subject, html_body)


def send_password_setup_email(to_email: str, reset_url: str) -> bool:
    """パスワード未設定(Googleログインのみ)のユーザーが再設定を申し込んだときのメール"""
    subject = "【Coachmark】パスワード設定のご案内"
    html_body = f"""
<!DOCTYPE html>
<html lang="ja">
<body style="font-family: 'Hiragino Sans', 'Noto Sans JP', sans-serif; background:#f8f7f2; padding:32px 16px;">
  <div style="max-width:560px; margin:0 auto; background:#fff; border-radius:12px; padding:32px; box-shadow:0 2px 8px rgba(0,0,0,0.06);">
    <div style="text-align:center; margin-bottom:24px;">
      <div style="font-size:40px;">🔑</div>
      <h1 style="font-size:20px; font-weight:700; color:#1a1916; margin:12px 0 4px;">パスワード設定</h1>
      <p style="font-size:14px; color:#706f68; margin:0;">Coachmark</p>
    </div>

    <p style="font-size:14px; color:#3a3935; line-height:1.8; margin:0 0 20px;">
      このアカウントは<strong>Googleでログイン</strong>できます。<br>
      ログイン画面の「Google で続ける」からお入りください。
    </p>
    <p style="font-size:14px; color:#3a3935; line-height:1.8; margin:0 0 20px;">
      メールアドレスとパスワードでもログインしたい場合は、下のボタンからパスワードを設定してください。
    </p>

    <div style="text-align:center; margin:0 0 24px;">
      <a href="{reset_url}"
         style="display:inline-block; background:#5B4FD6; color:#fff; font-size:14px; font-weight:600; padding:14px 32px; border-radius:8px; text-decoration:none;">
        パスワードを設定する
      </a>
    </div>

    <div style="background:#fef9ec; border:1px solid #f5e5a0; border-radius:8px; padding:14px 18px; margin:0 0 24px;">
      <p style="font-size:12px; color:#8a7a20; margin:0; line-height:1.7;">
        ⚠️ このリンクは<strong>1時間</strong>で有効期限が切れます。<br>
        心当たりのない場合はこのメールを無視してください。アカウントへの変更はされません。
      </p>
    </div>

    <hr style="border:none; border-top:1px solid #e8e6df; margin:0 0 16px;">
    <p style="font-size:11px; color:#9c9b94; text-align:center; margin:0;">
      Coachmark — ICFコーチングセッション分析ツール
    </p>
  </div>
</body>
</html>
"""
    return send_email(to_email, subject, html_body)


# ---------------------------------------------------------------------------
# 分析の完了・失敗メール(お知らせの体裁。絵文字は使わない)
# 文面の元: coachmark-first-analysis-emails-draft.md の T1・T2
# ---------------------------------------------------------------------------

_T_FOOTER_TEXT = (
    "Coachmark / ICFコーチングセッション分析ツール\n"
    "このメールは、分析の状況をお知らせするために自動でお送りしています。"
)


def _notice_html(
    paragraphs_html: str,
    footer_note: str = "このメールは、分析の状況をお知らせするために自動でお送りしています。",
) -> str:
    """T1・T2 共通の枠。本文のHTMLを受け取ってメール全体を返す"""
    return f"""<!DOCTYPE html>
<html lang="ja">
<body style="font-family: 'Hiragino Sans', 'Noto Sans JP', sans-serif; background:#f8f7f2; padding:32px 16px;">
  <div style="max-width:560px; margin:0 auto; background:#fff; border-radius:12px; padding:32px; box-shadow:0 2px 8px rgba(0,0,0,0.06);">
{paragraphs_html}
    <hr style="border:none; border-top:1px solid #e8e6df; margin:28px 0 16px;">
    <p style="font-size:11px; color:#9c9b94; margin:0; line-height:1.7;">
      Coachmark / ICFコーチングセッション分析ツール<br>
      {footer_note}
    </p>
  </div>
</body>
</html>
"""


def _p(text_html: str, margin: str = "0 0 20px") -> str:
    return (
        f'    <p style="font-size:14px; color:#3a3935; line-height:1.8; margin:{margin};">'
        f"{text_html}</p>\n"
    )


def _button(label: str, url: str) -> str:
    return (
        '    <div style="margin:0 0 24px;">\n'
        f'      <a href="{html.escape(url, quote=True)}" style="display:inline-block; background:#5B4FD6; color:#fff; '
        'font-size:14px; font-weight:600; padding:12px 28px; border-radius:8px; text-decoration:none;">'
        f"{html.escape(label)}</a>\n"
        "    </div>\n"
    )


def send_analysis_completed_email(to_email: str, name: str, report_url: str, is_first: bool = False) -> bool:
    """T1: 分析が完了しました。スコアやコメントの中身は本文に入れない"""
    subject = "【Coachmark】分析が完了しました"

    text_parts = [
        f"{name} さん",
        "アップロードいただいたセッションの分析が完了しました。",
        f"レポートを見る\n{report_url}",
        "レポートでは、8つのコンピテンシーごとのスコア、強みと改善点、\n"
        "次のセッションで試せる改善提案を確認できます。\n"
        "PDFと逐語録(Word)のダウンロードもできます。",
        "レポートと逐語録は180日間保存されます。\n"
        "音声ファイルは分析の完了時に削除済みです。",
    ]
    body = (
        _p(f"{html.escape(name)} さん")
        + _p("アップロードいただいたセッションの分析が完了しました。")
        + _button("レポートを見る", report_url)
        + _p(
            "レポートでは、8つのコンピテンシーごとのスコア、強みと改善点、"
            "次のセッションで試せる改善提案を確認できます。<br>"
            "PDFと逐語録(Word)のダウンロードもできます。"
        )
        + _p(
            "レポートと逐語録は180日間保存されます。<br>"
            "音声ファイルは分析の完了時に削除済みです。",
            margin="0",
        )
    )
    if is_first:
        text_parts.append(
            "はじめての分析、おつかれさまでした。\n"
            "次のセッションを分析すると、今回からの変化もコメントでお届けします。"
        )
        body += _p(
            "はじめての分析、おつかれさまでした。<br>"
            "次のセッションを分析すると、今回からの変化もコメントでお届けします。",
            margin="20px 0 0",
        )

    text = "\n\n".join(text_parts) + "\n\n" + _T_FOOTER_TEXT
    return send_email(to_email, subject, _notice_html(body), text=text, from_name="Coachmark")


def send_analysis_failed_email(
    to_email: str,
    name: str,
    reason: str,
    refunded: bool,
    analyze_url: str,
    guide_url: Optional[str] = None,
    paid_with_pass: bool = False,
) -> bool:
    """T2: 分析を完了できませんでした。

    refunded が False(返却が成立していない)のときは、件名と本文から返却の記載を外す。
    paid_with_pass が True(期間パスで払った分析)のときは、クレジット返却の代わりに
    「パスの利用回数は消費されていません」と書く。
    guide_url は録音の準備ガイドの公開後だけ渡す。
    返信先(REPLY_TO_EMAIL)が未設定のときは「このメールに返信」を使わない。
    """
    subject = "【Coachmark】分析を完了できませんでした"
    if refunded:
        subject += "(パスの利用回数は消費されていません)" if paid_with_pass else "(クレジットは返却済みです)"
    refund_line = "パスの利用回数は消費されていません。" if paid_with_pass else "消費したクレジットは返却済みです。"

    text_parts = [
        f"{name} さん",
        "アップロードいただいたセッションの分析を、完了できませんでした。\n"
        "ご不便をおかけして申し訳ありません。",
        f"理由: {reason}",
    ]
    body = (
        _p(f"{html.escape(name)} さん")
        + _p(
            "アップロードいただいたセッションの分析を、完了できませんでした。<br>"
            "ご不便をおかけして申し訳ありません。"
        )
        + _p(f"理由: {html.escape(reason)}")
    )

    if refunded:
        text_parts.append(
            f"{refund_line}\n"
            "お手数ですが、もう一度アップロードをお試しください。"
        )
        body += _p(
            f"{refund_line}<br>"
            "お手数ですが、もう一度アップロードをお試しください。"
        )
    else:
        text_parts.append("お手数ですが、もう一度アップロードをお試しください。")
        body += _p("お手数ですが、もう一度アップロードをお試しください。")

    text_parts.append(f"もう一度アップロードする\n{analyze_url}")
    body += _button("もう一度アップロードする", analyze_url)

    text_parts.append(
        "同じエラーが続くときは、次の2点をお試しください。\n"
        "・動画(mp4)ではなく、音声のみのファイル(m4a・mp3)を使う\n"
        "・通信が安定した場所でアップロードする"
    )
    body += _p(
        "同じエラーが続くときは、次の2点をお試しください。<br>"
        "・動画(mp4)ではなく、音声のみのファイル(m4a・mp3)を使う<br>"
        "・通信が安定した場所でアップロードする"
    )

    if guide_url:
        text_parts.append(f"録音の準備ガイド\n{guide_url}")
        body += _p(
            f'<a href="{html.escape(guide_url, quote=True)}" style="color:#5B4FD6;">録音の準備ガイド</a>'
        )

    if reply_to_address():
        closing = "解決しない場合は、このメールにそのまま返信してください。状況を確認します。"
    else:
        closing = (
            "解決しない場合は、ダッシュボードの「不具合を報告する」からお知らせください。"
            "状況を確認します。"
        )
    text_parts.append(closing)
    body += _p(closing, margin="0")

    text = "\n\n".join(text_parts) + "\n\n" + _T_FOOTER_TEXT
    return send_email(to_email, subject, _notice_html(body), text=text, from_name="Coachmark")


_PASS_FOOTER_NOTE = "このメールは、ご利用中のパスの有効期間をお知らせするために自動でお送りしています。"


def send_pass_expiry_email(
    to_email: str,
    name: str,
    pass_name: str,
    ends_at: datetime,
    analysis_remaining: int,
    dashboard_url: str,
) -> bool:
    """期間パスの有効期間がまもなく終わることを知らせる(1つのパスにつき1通)。

    ends_at はDBの時刻(UTC)。本文には日本時間で書く。
    """
    if ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=timezone.utc)
    jst = ends_at.astimezone(timezone(timedelta(hours=9)))
    ends_label = f"{jst.year}年{jst.month}月{jst.day}日 {jst.hour}:{jst.minute:02d}(日本時間)"
    subject = f"【Coachmark】{pass_name}の有効期間がまもなく終了します"

    text_parts = [
        f"{name} さん",
        f"ご利用中の「{pass_name}」の有効期間は、{ends_label}までです。\n"
        f"残りの利用回数は、分析{analysis_remaining}回分です。",
        f"ダッシュボードを開く\n{dashboard_url}",
        "有効期間が終わると、クレジットでの分析に戻ります。\n"
        "未使用の回数分の繰り越し・返金はできません。パスは自動更新されません。",
    ]
    body = (
        _p(f"{html.escape(name)} さん")
        + _p(
            f"ご利用中の「{html.escape(pass_name)}」の有効期間は、{html.escape(ends_label)}までです。<br>"
            f"残りの利用回数は、分析{analysis_remaining}回分です。"
        )
        + _button("ダッシュボードを開く", dashboard_url)
        + _p(
            "有効期間が終わると、クレジットでの分析に戻ります。<br>"
            "未使用の回数分の繰り越し・返金はできません。パスは自動更新されません。",
            margin="0",
        )
    )
    text = (
        "\n\n".join(text_parts)
        + "\n\nCoachmark / ICFコーチングセッション分析ツール\n" + _PASS_FOOTER_NOTE
    )
    return send_email(
        to_email, subject, _notice_html(body, footer_note=_PASS_FOOTER_NOTE),
        text=text, from_name="Coachmark",
    )


def send_admin_notice(subject: str, lines: list) -> bool:
    """運営通知(航平あて)。ADMIN_NOTIFY_EMAIL が未設定なら送らない"""
    to = (os.getenv("ADMIN_NOTIFY_EMAIL") or "").strip()
    if not to:
        return False
    text = "\n".join(lines)
    html_body = (
        '<pre style="font-family: ui-monospace, Menlo, Consolas, monospace; font-size:13px; '
        f'line-height:1.7; white-space:pre-wrap;">{html.escape(text)}</pre>'
    )
    return send_email(to, subject, html_body, text=text)
