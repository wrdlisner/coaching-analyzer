"""分析ジョブの失敗処理・返却・通知・打ち切りの共通処理

失敗時の処理は3か所から呼ばれる:
  1. routers/analyze.py の _run_analysis(分析処理の失敗)
  2. main.py の起動時(_fail_stale_jobs: 再デプロイ・クラッシュで中断されたジョブ)
  3. main.py の10分おきの打ち切り(止まったジョブ)
返却するクレジット数と利用者向けの文言は、必ずこのファイルで決める
(価格改定・90日パス対応で文言と戻し方が分岐するため、1か所に集めてある)。

戻し方は、ジョブが何で払われたか(analysis_jobs.paid_with)で分かれる:
  credit(または NULL=列の導入前): クレジットを返却し、credits 台帳に refund の行を作る
  pass: パスの analysis_used を減らす(クレジットと台帳には触れない)
戻す数は cost_units。NULL のジョブ(列の導入前)は analysis_tier から決める。
"""

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

import email_utils
import models
import pass_service
from database import SessionLocal

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("pending", "processing")

TIER_CREDITS = {"standard": 1, "deep": 2}
TIER_LABELS = {"standard": "通常分析", "deep": "ディープ分析"}

STAGE_LABELS = {
    "converting": "音声変換",
    "transcribing": "文字起こし",
    "analyzing": "AI分析",
    "reporting": "レポート生成",
}

# 失敗の表示(ダッシュボード)に出す期間
FAILED_VISIBLE_DAYS = 7
# アップロードの試行が started のまま残ったら abandoned にするまでの時間
ATTEMPT_ABANDON_MINUTES = 60

REFUND_NOTE = "クレジットは返却済みです。"
# 期間パスで払った分析が失敗したとき(REFUND_NOTE の代わりに出す)
PASS_RESTORE_NOTE = "パスの利用回数は消費されていません。"
PAID_WITH_PASS = "pass"
PAID_WITH_CREDIT = "credit"
REASON_INTERRUPTED = "サーバーの都合で分析が中断されました。"
REASON_UNEXPECTED = "分析処理中に予期しないエラーが発生しました。"
REASON_UNREADABLE_RESULT = "AIの分析結果を正しく受け取れませんでした。"
REASON_CONVERT_FAILED = (
    "音声ファイルを変換できませんでした。ファイルが壊れていないかを確認し、"
    "音声のみのファイル(m4a・mp3)でお試しください。"
)
RETRY_UPLOAD = "お手数ですが、もう一度アップロードしてください。"
RETRY_LATER = "時間をおいてもう一度お試しください。"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def job_stuck_minutes() -> int:
    """pending / processing のままこの分数を超えたジョブを打ち切る。

    2026-11-20 の実測: 受付〜完了は中央値 6分31秒、p95 9分15秒、最大 11分58秒(164件)。
    """
    try:
        return max(5, int(os.getenv("JOB_STUCK_MINUTES", "30")))
    except ValueError:
        return 30


def credits_for_tier(analysis_tier: Optional[str]) -> int:
    """ティアから消費(=返却)クレジット数を決める。NULL は列の導入前のジョブで standard 扱い"""
    return TIER_CREDITS.get(analysis_tier or "standard", 1)


def units_for_job(job: models.AnalysisJob) -> int:
    """このジョブが消費した数(=失敗時に戻す数)。cost_units が無いジョブは analysis_tier から決める"""
    return job.cost_units if job.cost_units else credits_for_tier(job.analysis_tier)


def paid_with_pass(job: models.AnalysisJob) -> bool:
    return job.paid_with == PAID_WITH_PASS and job.pass_id is not None


def reason_for_exception(exc: BaseException) -> str:
    """分析処理の例外を、利用者に見せる理由の文に直す。

    ValueError / RuntimeError は各モジュールが投げる利用者向けの文言。
    ただし JSON の解析エラー(ValueError の派生)と ffmpeg の出力は内部情報なので出さない。
    それ以外(DBエラー等)も汎用の文言に置き換える。
    """
    if isinstance(exc, json.JSONDecodeError):
        return REASON_UNREADABLE_RESULT
    if isinstance(exc, (ValueError, RuntimeError)):
        message = str(exc).strip()
        if message.startswith("ffmpeg変換に失敗しました"):
            return REASON_CONVERT_FAILED
        if message:
            return message if message.endswith(("。", "!", "！")) else message + "。"
    return REASON_UNEXPECTED


def display_error_message(job: models.AnalysisJob) -> Optional[str]:
    """画面に出す失敗の文言(§2.7)。理由 + 返却の一文 + 次の行動。

    refunded_credits が NULL の失敗ジョブは、この仕組みの導入前のもの。
    当時の error_message は文言が完結しているので、そのまま返す。
    """
    if job.status != "failed":
        return None
    reason = (job.error_message or REASON_UNEXPECTED).strip()
    if job.refunded_credits is None:
        return reason
    parts = [reason]
    if job.refunded_credits > 0:
        parts.append(PASS_RESTORE_NOTE if paid_with_pass(job) else REFUND_NOTE)
    if reason.startswith(REASON_INTERRUPTED):
        parts.append(RETRY_UPLOAD)
    elif reason.startswith((REASON_UNEXPECTED, REASON_UNREADABLE_RESULT)):
        parts.append(RETRY_LATER)
    return "".join(parts)


def fail_job(db, job_id: UUID, reason: str) -> Optional[models.AnalysisJob]:
    """処理中のジョブを failed にし、受付時に減算したクレジット(またはパスの回数)を戻す。

    状態の更新と返却を1つのトランザクションで行う。ジョブの行をロックして
    「まだ処理中か」を確かめるので、打ち切りと分析処理の失敗が重なっても
    返却は1回だけになる。すでに処理中でなければ None を返す(何もしない)。
    """
    job = (
        db.query(models.AnalysisJob)
        .filter(
            models.AnalysisJob.id == job_id,
            models.AnalysisJob.status.in_(ACTIVE_STATUSES),
        )
        .with_for_update()
        .first()
    )
    if job is None:
        db.rollback()
        return None

    refund = units_for_job(job)
    by_pass = paid_with_pass(job)
    now = utcnow()
    job.status = "failed"
    job.error_message = reason
    job.refunded_credits = refund
    job.updated_at = now

    if by_pass:
        # パスで払った分析: パスの利用回数を戻す。クレジットと台帳には触れない
        pass_service.restore(db, job.pass_id, refund)
    else:
        db.query(models.User).filter(models.User.id == job.user_id).update(
            {models.User.credits: models.User.credits + refund}, synchronize_session=False
        )
        db.add(models.Credit(user_id=job.user_id, amount=refund, reason="refund"))
    db.commit()
    if by_pass:
        logger.info(f"[job {job_id}] failed にして パスに {refund} 回分を戻しました: {reason}")
    else:
        logger.info(f"[job {job_id}] failed にして {refund} クレジットを返却しました: {reason}")
    return job


# ---------------------------------------------------------------------------
# 通知(メール)。送信の失敗で、分析結果の保存や返却を巻き戻さない
# ---------------------------------------------------------------------------

def _claim_notification(db, job_id: UUID) -> bool:
    """notified_at が NULL のときだけ時刻を入れる。入れられたら True(=送ってよい)"""
    updated = (
        db.query(models.AnalysisJob)
        .filter(models.AnalysisJob.id == job_id, models.AnalysisJob.notified_at == None)  # noqa: E711
        .update({models.AnalysisJob.notified_at: utcnow()}, synchronize_session=False)
    )
    db.commit()
    return bool(updated)


def notify_user_job_result(job_id: UUID, is_first: bool = False) -> None:
    """完了(T1)または失敗(T2)のメールを利用者に送る。1ジョブにつき1通だけ"""
    if not email_utils.analysis_emails_enabled():
        return
    db = SessionLocal()
    try:
        job = db.query(models.AnalysisJob).filter(models.AnalysisJob.id == job_id).first()
        if job is None or job.status not in ("completed", "failed"):
            return
        user = db.query(models.User).filter(models.User.id == job.user_id).first()
        if user is None:
            return
        if not _claim_notification(db, job_id):
            return

        base = email_utils.frontend_url()
        if job.status == "completed":
            if job.session_id is None:
                return
            sent = email_utils.send_analysis_completed_email(
                user.email, user.name, f"{base}/report/{job.session_id}", is_first=is_first,
            )
        else:
            sent = email_utils.send_analysis_failed_email(
                user.email,
                user.name,
                reason=(job.error_message or REASON_UNEXPECTED),
                refunded=bool(job.refunded_credits),
                analyze_url=f"{base}/analyze",
                guide_url=f"{base}/guide/recording" if email_utils.recording_guide_enabled() else None,
                paid_with_pass=paid_with_pass(job),
            )
        if not sent:
            # 送れなかったら印を外す(送ったことにしない)
            db.query(models.AnalysisJob).filter(models.AnalysisJob.id == job_id).update(
                {models.AnalysisJob.notified_at: None}, synchronize_session=False
            )
            db.commit()
    except Exception:
        logger.error(f"[job {job_id}] 完了・失敗メールの送信処理に失敗", exc_info=True)
        db.rollback()
    finally:
        db.close()


def _file_ext(filename: Optional[str]) -> str:
    if not filename or "." not in filename:
        return "?"
    return filename.rsplit(".", 1)[-1].lower()[:8]


def _size_mb(size_bytes: Optional[int]) -> str:
    if not size_bytes:
        return "?"
    return f"{size_bytes / (1024 * 1024):.1f}"


def _fmt(dt: Optional[datetime]) -> str:
    return dt.strftime("%Y-%m-%d %H:%M UTC") if dt else "未"


def notify_admin_job(job_id: UUID, user_agent: Optional[str] = None, detail: Optional[str] = None) -> None:
    """運営通知。ジョブが failed になったとき、または利用者が「不具合を報告する」を押したとき。

    user_agent を渡すと「利用者からの報告」として送る。detail は利用者に見せない内部の詳細。
    """
    if not (os.getenv("ADMIN_NOTIFY_EMAIL") or "").strip():
        return
    db = SessionLocal()
    try:
        job = db.query(models.AnalysisJob).filter(models.AnalysisJob.id == job_id).first()
        if job is None:
            return
        user = db.query(models.User).filter(models.User.id == job.user_id).first()
        user_email = user.email if user else "?"
        tier = job.analysis_tier or "standard"
        ext = _file_ext(job.original_filename)
        kind = "不具合報告" if user_agent is not None else "分析失敗"
        subject = f"[coachmark] {kind} {user_email} / {tier} / {ext} {_size_mb(job.file_size_bytes)}MB"
        lines = [
            f"ジョブID: {job.id}",
            f"ユーザー: {user_email}(登録 {_fmt(user.created_at) if user else '?'}、"
            f"初回分析 {_fmt(user.first_analysis_at) if user else '?'})",
            f"受付: {_fmt(job.created_at)}",
            f"発生: {_fmt(job.updated_at)}",
            f"状態: {job.status}",
            f"段階: {job.stage or '(受付直後)'}",
            f"理由: {job.error_message or '(なし)'}",
        ]
        if detail:
            lines.append(f"詳細: {detail[:500]}")
        lines += [
            f"ファイル: {ext} / {_size_mb(job.file_size_bytes)}MB",
            f"支払い: {'90日パス' if paid_with_pass(job) else 'クレジット'}",
            f"{'パスに戻した回数' if paid_with_pass(job) else '返金'}: "
            f"{job.refunded_credits if job.refunded_credits is not None else '(記録なし)'}",
            f"利用者からの報告: {'あり(' + (user_agent or '?')[:300] + ')' if user_agent is not None else 'なし'}",
        ]
        email_utils.send_admin_notice(subject, lines)
    except Exception:
        logger.error(f"[job {job_id}] 運営通知の送信に失敗", exc_info=True)
    finally:
        db.close()


def notify_admin_attempt(attempt_id: UUID, user_agent: Optional[str]) -> None:
    """運営通知。ジョブが作られる前(アップロード中)の失敗を、利用者が報告したとき"""
    if not (os.getenv("ADMIN_NOTIFY_EMAIL") or "").strip():
        return
    db = SessionLocal()
    try:
        attempt = db.query(models.UploadAttempt).filter(models.UploadAttempt.id == attempt_id).first()
        if attempt is None:
            return
        user = db.query(models.User).filter(models.User.id == attempt.user_id).first()
        user_email = user.email if user else "?"
        tier = attempt.analysis_tier or "standard"
        ext = attempt.file_ext or "?"
        subject = f"[coachmark] 不具合報告(アップロード) {user_email} / {tier} / {ext} {_size_mb(attempt.file_size_bytes)}MB"
        lines = [
            f"試行ID: {attempt.id}",
            f"ユーザー: {user_email}(登録 {_fmt(user.created_at) if user else '?'}、"
            f"初回分析 {_fmt(user.first_analysis_at) if user else '?'})",
            f"開始: {_fmt(attempt.created_at)}",
            f"更新: {_fmt(attempt.updated_at)}",
            f"状態: {attempt.status}",
            f"画面が受け取ったエラー: {attempt.error_detail or '(なし)'}",
            f"ファイル: {ext} / {_size_mb(attempt.file_size_bytes)}MB",
            f"ジョブID: {attempt.job_id or '(作られていない)'}",
            f"利用者からの報告: あり({(user_agent or '?')[:300]})",
        ]
        email_utils.send_admin_notice(subject, lines)
    except Exception:
        logger.error(f"[attempt {attempt_id}] 運営通知の送信に失敗", exc_info=True)
    finally:
        db.close()


def fail_and_notify(job_id: UUID, reason: str, detail: Optional[str] = None) -> bool:
    """ジョブを failed にして返却し、利用者と運営に知らせる。処理中でなければ何もしない"""
    db = SessionLocal()
    try:
        job = fail_job(db, job_id, reason)
    except Exception:
        logger.error(f"[job {job_id}] failed への更新・返却に失敗", exc_info=True)
        db.rollback()
        return False
    finally:
        db.close()
    if job is None:
        return False
    notify_user_job_result(job_id)
    notify_admin_job(job_id, detail=detail)
    return True


# ---------------------------------------------------------------------------
# 止まったジョブの打ち切り・放置された試行の掃除
# ---------------------------------------------------------------------------

def fail_interrupted_jobs(older_than_minutes: Optional[int] = None) -> int:
    """pending / processing のまま残っているジョブを failed にして返却する。

    older_than_minutes=None: 起動時用。バックグラウンドタスクはプロセスと共に消えるため、
      起動時点で残っているジョブはすべて再開不能として扱う。
    older_than_minutes=N: 定期実行用。受付からN分を超えたものだけを打ち切る。
    """
    db = SessionLocal()
    try:
        query = db.query(models.AnalysisJob.id).filter(
            models.AnalysisJob.status.in_(ACTIVE_STATUSES)
        )
        if older_than_minutes is not None:
            query = query.filter(
                models.AnalysisJob.created_at < utcnow() - timedelta(minutes=older_than_minutes)
            )
        job_ids = [row[0] for row in query.all()]
    except Exception:
        logger.error("中断ジョブの検索に失敗", exc_info=True)
        return 0
    finally:
        db.close()

    count = 0
    for job_id in job_ids:
        if fail_and_notify(job_id, REASON_INTERRUPTED):
            count += 1
    if count:
        logger.info(f"中断されたジョブ {count} 件を failed にして返却しました")
    return count


def mark_abandoned_attempts() -> int:
    """started のまま60分たったアップロードの試行を abandoned にする"""
    db = SessionLocal()
    try:
        now = utcnow()
        updated = (
            db.query(models.UploadAttempt)
            .filter(
                models.UploadAttempt.status == "started",
                models.UploadAttempt.created_at < now - timedelta(minutes=ATTEMPT_ABANDON_MINUTES),
            )
            .update(
                {models.UploadAttempt.status: "abandoned", models.UploadAttempt.updated_at: now},
                synchronize_session=False,
            )
        )
        db.commit()
        return int(updated or 0)
    except Exception:
        logger.error("放置されたアップロード試行の更新に失敗", exc_info=True)
        db.rollback()
        return 0
    finally:
        db.close()
