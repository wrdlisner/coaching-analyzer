"""Analyze router: upload audio and run full analysis pipeline (async job)"""

import logging
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, UploadFile, File, Form, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

import email_utils
import job_service
import models
import pass_service
import schemas
import auth as auth_utils
from database import get_db, SessionLocal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["analyze"])


# ---------------------------------------------------------------------------
# 分析ティア定義
# モデルIDはクライアントから受け取らず、必ずこのマップでサーバー側解決する
# ---------------------------------------------------------------------------
ANALYSIS_TIERS = {
    "standard": {"label": "通常分析", "model": "claude-sonnet-4-6", "credits": 1, "deep": False},
    "deep": {"label": "ディープ分析", "model": "claude-opus-4-8", "credits": 2, "deep": True},
}
# 失敗時に返却する数は job_service 側で analysis_tier から決める。ここの credits と必ず一致させる
assert all(job_service.TIER_CREDITS.get(k) == v["credits"] for k, v in ANALYSIS_TIERS.items())

MAX_UPLOAD_BYTES = 500 * 1024 * 1024
UPLOAD_CHUNK_BYTES = 1024 * 1024


# ---------------------------------------------------------------------------
# Background task
# ---------------------------------------------------------------------------

def _build_prev_summary(prev: models.Session) -> str:
    """前回セッションのscores JSONから、差分コメント生成用のコンパクトな要約を組み立てる。

    「前回」は同じ利用者(コーチ)の直前の分析1件。クライアントは記録していないので、
    今回と同じクライアントとのセッションとは限らない。そのことを要約の冒頭で伝える。
    前回の差分コメント(前々回との比較)は入れない。入れると、渡していない回のことまで
    「3回続けて」のように語られてしまうため。
    """
    scores = prev.scores or {}
    lines = [
        "※ 直前の分析1件ぶんの要約です。今回と同じクライアントとのセッションとは限りません。",
        f"前回分析日: {prev.created_at.strftime('%Y-%m-%d')}",
        f"平均スコア: {prev.avg_score:.1f} / 5.0",
    ]
    comps = scores.get("competencies") or []
    if comps:
        lines.append(
            "コンピテンシー別スコア: "
            + " / ".join(f"C{c.get('id')}:{c.get('score')}" for c in comps if c.get("id"))
        )
    si = scores.get("strengths_improvements") or {}
    improvements = si.get("improvements") or []
    if improvements:
        lines.append("前回の改善指摘:")
        lines.extend(f"- {imp}" for imp in improvements[:4])
    return "\n".join(lines)


def _run_analysis(job_id: UUID, user_id: UUID, input_path: Path, suffix: str, session_type: str, analysis_tier: str = "standard"):
    """バックグラウンドで分析パイプラインを実行する"""
    db = SessionLocal()
    mp3_path = None
    is_temp_mp3 = False
    tier = ANALYSIS_TIERS.get(analysis_tier, ANALYSIS_TIERS["standard"])
    completed = False

    def cleanup():
        """アップロードされた音声と変換後の一時ファイルを消す(何度呼んでもよい)"""
        for path, is_ours in ((mp3_path, is_temp_mp3), (input_path, True)):
            try:
                if is_ours and path and path.exists():
                    path.unlink()
            except OSError:
                logger.warning(f"[job {job_id}] 一時ファイルの削除に失敗: {path}", exc_info=True)

    def set_stage(stage: str):
        job.stage = stage
        job.updated_at = datetime.now(timezone.utc)
        db.commit()

    try:
        # ジョブを processing に更新
        job = db.query(models.AnalysisJob).filter(models.AnalysisJob.id == job_id).first()
        if not job or job.status != "pending":
            # 受付直後に打ち切られた等。処理しない(返却は打ち切り側で済んでいる)
            return
        job.status = "processing"
        set_stage("converting")

        # Convert to mp3 if needed
        from modules.converter import convert_to_mp3
        mp3_path, is_temp_mp3 = convert_to_mp3(input_path)

        # Transcribe
        set_stage("transcribing")
        from modules.transcriber import transcribe
        transcription = transcribe(mp3_path)

        # Analyze
        from modules.analyzer import (
            analyze_session, ENGINE_VERSION, EVAL_MODE_ACC, EVAL_MODE_STANDARD,
        )

        # ユーザーの目標資格から評価モードを決定（現状はACCのみ専用軸。他は標準軸）
        user = db.query(models.User).filter(models.User.id == user_id).first()
        evaluation_mode = EVAL_MODE_ACC if user and user.icf_level == "acc" else EVAL_MODE_STANDARD

        # 前回セッション（差分コメント生成用。初回分析ではNone）
        prev = (
            db.query(models.Session)
            .filter(models.Session.user_id == user_id)
            .order_by(models.Session.created_at.desc())
            .first()
        )
        prev_summary = _build_prev_summary(prev) if prev else None

        set_stage("analyzing")
        is_follow_up = session_type == "follow_up"
        analysis = analyze_session(
            transcription["utterances"],
            is_follow_up=is_follow_up,
            model=tier["model"],
            deep=tier["deep"],
            evaluation_mode=evaluation_mode,
            prev_summary=prev_summary,
        )

        # Generate PDF
        set_stage("reporting")
        from modules.analyzer import EVAL_MODE_LABELS
        engine_label = f"{EVAL_MODE_LABELS.get(evaluation_mode, evaluation_mode)} · v{ENGINE_VERSION}"
        with tempfile.TemporaryDirectory() as tmp_dir:
            from modules.reporter import generate_report
            pdf_path = generate_report(
                analysis=analysis,
                transcription=transcription,
                output_dir=Path(tmp_dir),
                engine_label=engine_label,
                diff_comment=analysis.get("diff_comment"),
                prev_date_label=f"{prev.created_at.month}/{prev.created_at.day}" if prev else None,
            )
            pdf_bytes = pdf_path.read_bytes()

        # Compute metrics
        competencies = analysis.get("competencies", [])
        avg_score = (
            sum(c["score"] for c in competencies) / len(competencies)
            if competencies else 0.0
        )
        total_chars = transcription["coach_word_count"] + transcription["client_word_count"]
        coach_ratio = (
            round(transcription["coach_word_count"] / total_chars * 100)
            if total_chars > 0 else 0
        )
        scores_json = {
            "analysis_tier": analysis_tier,
            "competencies": competencies,
            "overall_summary": analysis.get("overall_summary", ""),
            "qualification_comment": analysis.get("qualification_comment", ""),
            "strengths_improvements": analysis.get("strengths_improvements"),
            "pcc_fulfillment_rate": analysis.get("pcc_fulfillment_rate", 0.0),
            "mcc_evaluation": analysis.get("mcc_evaluation"),
            "deep_dive": analysis.get("deep_dive"),
        }
        # 前回からの差分コメント（初回分析ではキー自体なし）
        if prev is not None and analysis.get("diff_comment"):
            scores_json["diff_comment"] = {
                "text": analysis["diff_comment"],
                "prev_session_id": str(prev.id),
                "prev_created_at": prev.created_at.isoformat(),
            }

        # Save session
        # （クレジットはアップロード受付時に減算済み。userは評価モード決定時にロード済み）
        session = models.Session(
            user_id=user_id,
            duration_seconds=transcription["duration_seconds"],
            coach_ratio=float(coach_ratio),
            avg_score=avg_score,
            scores=scores_json,
            pdf_data=pdf_bytes,
            evaluation_mode=evaluation_mode,
            engine_version=ENGINE_VERSION,
            transcript_json=transcription["utterances"],
            expires_at=datetime.now(timezone.utc) + timedelta(days=180),
        )
        db.add(session)
        db.flush()

        # ジョブを completed に更新。行をロックして、打ち切りと重ならないようにする
        now = datetime.now(timezone.utc)
        job = (
            db.query(models.AnalysisJob)
            .filter(models.AnalysisJob.id == job_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if job.status == "failed":
            # 打ち切り(返却済み)のあとで処理が完走した。結果は保存して completed に上書きする。
            # クレジット・パスの回数の再徴収はしない。失敗メールは送信済みなので、完了メールを送れるよう印を外す
            logger.warning(
                f"[job {job_id}] 打ち切り後に分析が完走しました。completed に上書きします"
                f"(戻し済みの {job.refunded_credits} "
                f"{'回分(パス)' if job_service.paid_with_pass(job) else 'クレジット'}は再徴収しません)"
            )
            job.error_message = None
            job.notified_at = None
        job.status = "completed"
        job.stage = None
        job.session_id = session.id
        job.updated_at = now

        # 初回の分析完了を記録する(sessions は180日で消えるため、判定はこの列で行う)
        is_first = bool(
            db.query(models.User)
            .filter(models.User.id == user_id, models.User.first_analysis_at == None)  # noqa: E711
            .update({models.User.first_analysis_at: now}, synchronize_session=False)
        )
        db.commit()
        completed = True

        logger.info(f"[job {job_id}] completed: session_id={session.id} first={is_first}")

        # 音声を消してから完了メールを送る(本文に「音声ファイルは削除済み」と書くため)
        cleanup()
        job_service.notify_user_job_result(job_id, is_first=is_first)

        # 初回分析完了時：紹介者に+1クレジット付与
        # レポート保存とは別トランザクションにする（付与失敗が完了済み分析を
        # 巻き込んでロールバックさせないため）
        # 「初回」は first_analysis_at が今回入ったかどうかで判定する
        # (セッション数で数えると、180日で消えたあとに再付与されうる)
        try:
            if is_first and user.referred_by:
                referrer = db.query(models.User).filter(models.User.id == user.referred_by).first()
                if referrer:
                    referrer.credits += 1
                    db.add(models.Credit(
                        user_id=referrer.id,
                        amount=1,
                        reason="referral",
                    ))
                    db.commit()
                    logger.info(f"[job {job_id}] 紹介者 {referrer.id} に+1クレジット付与")
        except Exception:
            logger.error(f"[job {job_id}] 紹介ボーナス付与に失敗（分析結果は保存済み）", exc_info=True)
            db.rollback()

        # プロフィールインサイト（AIから見たあなた・タイプ診断）を再生成
        # 分析保存とは別トランザクション（失敗しても完了済み分析を巻き込まない）
        # TODO: 再生成頻度は暫定「分析完了ごと」（引き継ぎ書§4）。コストが問題になれば間引く
        try:
            from modules.insights import generate_profile_insight
            recent_sessions = (
                db.query(models.Session)
                .filter(models.Session.user_id == user_id)
                .order_by(models.Session.created_at.desc())
                .limit(10)
                .all()
            )
            sessions_data = [
                {
                    "created_at": s.created_at.strftime("%Y-%m-%d"),
                    "avg_score": s.avg_score,
                    "scores": s.scores,
                }
                for s in recent_sessions
            ]
            payload = generate_profile_insight(sessions_data)
            if payload:
                insight_row = db.query(models.UserInsight).filter(
                    models.UserInsight.user_id == user_id,
                    models.UserInsight.kind == "profile",
                ).first()
                if insight_row:
                    insight_row.payload = payload
                    insight_row.engine_version = ENGINE_VERSION
                    insight_row.updated_at = datetime.now(timezone.utc)
                else:
                    db.add(models.UserInsight(
                        user_id=user_id, kind="profile",
                        payload=payload, engine_version=ENGINE_VERSION,
                    ))
                db.commit()
                logger.info(f"[job {job_id}] プロフィールインサイトを更新")
        except Exception:
            logger.error(f"[job {job_id}] インサイト生成に失敗（分析結果は保存済み）", exc_info=True)
            db.rollback()

    except Exception as e:
        logger.error(f"[job {job_id}] failed: {e}", exc_info=True)
        db.rollback()
        if completed:
            # 結果の保存後(通知など)の失敗。分析自体は完了しているので failed にしない
            return
        cleanup()
        # failed への更新・返却・失敗メール・運営通知。利用者向けの理由は job_service が決める
        # (打ち切りと重なった場合は、先に処理した側だけが返却する)
        job_service.fail_and_notify(
            job_id,
            job_service.reason_for_exception(e),
            detail=f"{type(e).__name__}: {e}",
        )
    finally:
        db.close()
        cleanup()


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

class _UploadTooLarge(Exception):
    pass


def _save_upload(src, dst_path: Path, limit: int) -> int:
    """アップロードされたファイルを1MBずつ一時ファイルに書き、サイズを数える。

    ファイル全体をメモリに読まない(最大500MBをメモリに載せるとプロセスが落ちうる)。
    limit を超えた時点で打ち切る。
    """
    total = 0
    with open(dst_path, "wb") as out:
        while True:
            chunk = src.read(UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise _UploadTooLarge()
            out.write(chunk)
    return total


def _parse_uuid(value: Optional[str]) -> Optional[UUID]:
    if not value:
        return None
    try:
        return UUID(str(value))
    except ValueError:
        return None


@router.post("/analyze", response_model=schemas.JobAcceptedResponse, status_code=202)
async def analyze_audio(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    session_type: str = Form("initial"),
    analysis_tier: str = Form("standard"),
    attempt_id: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    logger.info(f"[analyze] session_type='{session_type}' tier='{analysis_tier}' file='{file.filename}' user={current_user.email}")

    # ティアの検証（不正値は400）
    tier = ANALYSIS_TIERS.get(analysis_tier)
    if tier is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不正な分析プランが指定されました",
        )

    # 拡張子チェック
    filename = file.filename or "upload"
    suffix = Path(filename).suffix.lower()
    if suffix not in (".mp3", ".mp4", ".m4a"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="mp3、mp4、m4aファイルのみアップロードできます",
        )

    # ファイルサイズチェック（フロントエンドと同じ500MB上限をサーバー側でも強制）
    too_large = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="ファイルサイズは500MB以下にしてください",
    )
    if file.size is not None and file.size > MAX_UPLOAD_BYTES:
        raise too_large

    # アップロードファイルを永続的な一時ファイルに保存(1MBずつ。メモリには全体を載せない)
    tmp_input = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    tmp_input.close()
    input_path = Path(tmp_input.name)
    try:
        file_size = await run_in_threadpool(_save_upload, file.file, input_path, MAX_UPLOAD_BYTES)
    except _UploadTooLarge:
        input_path.unlink(missing_ok=True)
        raise too_large
    except Exception:
        input_path.unlink(missing_ok=True)
        raise
    if file_size == 0:
        input_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ファイルが空です。別のファイルでお試しください",
        )

    try:
        # 受付時に、消費を原子的に行う(分析失敗時は job_service.fail_job で戻す)。
        # 1. 有効な期間パスがあり、残りが今回の回数分以上なら、パスで払う
        # 2. パスで払えなければ、クレジットで払う(パスの残り1回分でディープ分析を選んだ場合もここ)
        # 3. どちらも足りなければ 402
        cost = tier["credits"]
        now = job_service.utcnow()
        pass_id = pass_service.consume(db, current_user.id, cost, now)
        if pass_id is None:
            # 残高チェックと減算を1つのUPDATEで行い、同時アップロードによる二重消費を防ぐ
            updated = (
                db.query(models.User)
                .filter(
                    models.User.id == current_user.id,
                    models.User.credits >= cost,
                )
                .update({models.User.credits: models.User.credits - cost}, synchronize_session=False)
            )
            if not updated:
                if pass_service.get_active_pass(db, current_user.id, now) is not None:
                    detail = (
                        f"パスの残り回数とクレジットが不足しています"
                        f"（{tier['label']}にはパスの{cost}回分、または{cost}クレジットが必要です）"
                    )
                else:
                    detail = f"クレジットが不足しています（{tier['label']}には{cost}クレジット必要です）"
                raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=detail)
            # パスで払ったときは credits 台帳に行を作らない
            db.add(models.Credit(user_id=current_user.id, amount=-cost, reason="analysis"))

        # ジョブをDBに登録
        job = models.AnalysisJob(
            user_id=current_user.id,
            status="pending",
            analysis_tier=analysis_tier,
            original_filename=filename[:255],
            file_size_bytes=file_size,
            paid_with=job_service.PAID_WITH_PASS if pass_id else job_service.PAID_WITH_CREDIT,
            pass_id=pass_id,
            cost_units=cost,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
    except Exception:
        db.rollback()
        input_path.unlink(missing_ok=True)
        raise

    # アップロード試行の記録を「受付済み」にする(計測用。失敗しても受付には影響させない)
    attempt_uuid = _parse_uuid(attempt_id)
    if attempt_uuid:
        try:
            db.query(models.UploadAttempt).filter(
                models.UploadAttempt.id == attempt_uuid,
                models.UploadAttempt.user_id == current_user.id,
            ).update(
                {
                    models.UploadAttempt.status: "accepted",
                    models.UploadAttempt.job_id: job.id,
                    models.UploadAttempt.updated_at: datetime.now(timezone.utc),
                },
                synchronize_session=False,
            )
            db.commit()
        except Exception:
            logger.warning(f"[analyze] attempt {attempt_id} の更新に失敗", exc_info=True)
            db.rollback()

    # バックグラウンドタスクとして分析を起動
    background_tasks.add_task(
        _run_analysis,
        job_id=job.id,
        user_id=current_user.id,
        input_path=input_path,
        suffix=suffix,
        session_type=session_type,
        analysis_tier=analysis_tier,
    )

    logger.info(f"[analyze] job {job.id} queued ({file_size} bytes)")
    return schemas.JobAcceptedResponse(job_id=job.id)


@router.get("/analyze/status/{job_id}", response_model=schemas.JobStatusResponse)
def get_job_status(
    job_id: UUID,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    job = _get_own_job(db, job_id, current_user)
    return schemas.JobStatusResponse(
        job_id=job.id,
        status=job.status,
        stage=job.stage if job.status in job_service.ACTIVE_STATUSES else None,
        session_id=job.session_id,
        error_message=job_service.display_error_message(job),
    )


# ---------------------------------------------------------------------------
# 自分のジョブの状況(ページを閉じても、処理中・失敗が分かるようにする)
# ---------------------------------------------------------------------------

def _get_own_job(db: Session, job_id: UUID, user: models.User) -> models.AnalysisJob:
    job = db.query(models.AnalysisJob).filter(
        models.AnalysisJob.id == job_id,
        models.AnalysisJob.user_id == user.id,
    ).first()
    if not job:
        raise HTTPException(status_code=404, detail="ジョブが見つかりません")
    return job


@router.get("/analyze/jobs/active", response_model=schemas.ActiveJobResponse)
def get_active_job(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    """処理中のジョブ、または閉じていない直近(7日以内)の失敗を、新しい順に1件返す。

    失敗のあとに別の分析が完了している場合、その失敗は出さない(もう解決しているため)。
    """
    now = datetime.now(timezone.utc)
    candidates = (
        db.query(models.AnalysisJob)
        .filter(
            models.AnalysisJob.user_id == current_user.id,
            or_(
                models.AnalysisJob.status.in_(job_service.ACTIVE_STATUSES),
                and_(
                    models.AnalysisJob.status == "failed",
                    models.AnalysisJob.dismissed_at == None,  # noqa: E711
                    models.AnalysisJob.created_at >= now - timedelta(days=job_service.FAILED_VISIBLE_DAYS),
                ),
            ),
        )
        .order_by(models.AnalysisJob.created_at.desc())
        .limit(5)
        .all()
    )
    last_completed = (
        db.query(models.AnalysisJob.created_at)
        .filter(
            models.AnalysisJob.user_id == current_user.id,
            models.AnalysisJob.status == "completed",
        )
        .order_by(models.AnalysisJob.created_at.desc())
        .first()
    )
    last_completed_at = last_completed[0] if last_completed else None

    job = None
    for candidate in candidates:
        superseded = (
            candidate.status == "failed"
            and last_completed_at is not None
            and last_completed_at > candidate.created_at
        )
        if not superseded:
            job = candidate
            break

    active = None
    if job is not None:
        active = schemas.ActiveJob(
            job_id=job.id,
            status=job.status,
            stage=job.stage if job.status in job_service.ACTIVE_STATUSES else None,
            analysis_tier=job.analysis_tier,
            original_filename=job.original_filename,
            created_at=job.created_at,
            error_message=job_service.display_error_message(job),
            refunded=bool(job.refunded_credits),
            session_id=job.session_id,
            reported=job.reported_at is not None,
        )
    return schemas.ActiveJobResponse(
        job=active,
        email_notifications=email_utils.analysis_emails_enabled(),
    )


@router.post("/analyze/jobs/{job_id}/dismiss", response_model=schemas.SuccessResponse)
def dismiss_job(
    job_id: UUID,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    """失敗の表示を閉じる"""
    job = _get_own_job(db, job_id, current_user)
    if job.status == "failed" and job.dismissed_at is None:
        job.dismissed_at = datetime.now(timezone.utc)
        db.commit()
    return {"success": True}


@router.post("/analyze/jobs/{job_id}/report", response_model=schemas.SuccessResponse)
def report_job(
    job_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    """「不具合を報告する」。運営にジョブの情報を送る(1ジョブにつき1回)"""
    job = _get_own_job(db, job_id, current_user)
    if job.reported_at is None:
        job.reported_at = datetime.now(timezone.utc)
        db.commit()
        background_tasks.add_task(
            job_service.notify_admin_job, job.id, user_agent=request.headers.get("user-agent", ""),
        )
    return {"success": True}


# ---------------------------------------------------------------------------
# アップロードの試行(計測用)
# サーバーに届く前に切れたアップロードは他のどこにも記録が残らないため、
# 画面がアップロードを始める前に1行作り、結果を後から書き込む
# ---------------------------------------------------------------------------

def _get_own_attempt(db: Session, attempt_id: UUID, user: models.User) -> models.UploadAttempt:
    attempt = db.query(models.UploadAttempt).filter(
        models.UploadAttempt.id == attempt_id,
        models.UploadAttempt.user_id == user.id,
    ).first()
    if not attempt:
        raise HTTPException(status_code=404, detail="記録が見つかりません")
    return attempt


def _attempt_response(attempt: models.UploadAttempt) -> schemas.UploadAttemptResponse:
    return schemas.UploadAttemptResponse(
        attempt_id=attempt.id, status=attempt.status, job_id=attempt.job_id,
    )


@router.post("/analyze/attempts", response_model=schemas.UploadAttemptResponse)
def create_upload_attempt(
    body: schemas.UploadAttemptCreateRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    ext = (body.file_ext or "").strip().lower().lstrip(".")[:8] or None
    size = body.file_size_bytes if body.file_size_bytes and body.file_size_bytes > 0 else None
    attempt = models.UploadAttempt(
        user_id=current_user.id,
        file_ext=ext,
        file_size_bytes=size,
        analysis_tier=body.analysis_tier if body.analysis_tier in ANALYSIS_TIERS else None,
        status="started",
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    return _attempt_response(attempt)


@router.get("/analyze/attempts/{attempt_id}", response_model=schemas.UploadAttemptResponse)
def get_upload_attempt(
    attempt_id: UUID,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    """アップロードがエラーで終わったとき、実はジョブが作られていたかを画面が確かめる"""
    return _attempt_response(_get_own_attempt(db, attempt_id, current_user))


@router.patch("/analyze/attempts/{attempt_id}", response_model=schemas.UploadAttemptResponse)
def update_upload_attempt(
    attempt_id: UUID,
    body: schemas.UploadAttemptUpdateRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    """画面が受け取ったエラーを記録する。受付済み(accepted)の記録は上書きしない"""
    if body.status != "failed":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="status は failed のみ指定できます")
    attempt = _get_own_attempt(db, attempt_id, current_user)
    if attempt.status in ("started", "abandoned"):
        attempt.status = "failed"
        attempt.error_detail = (body.error_detail or "")[:500] or None
        attempt.updated_at = datetime.now(timezone.utc)
        db.commit()
    return _attempt_response(attempt)


@router.post("/analyze/attempts/{attempt_id}/report", response_model=schemas.SuccessResponse)
def report_upload_attempt(
    attempt_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    """ジョブが作られる前(アップロード中)の失敗に対する「不具合を報告する」"""
    attempt = _get_own_attempt(db, attempt_id, current_user)
    if attempt.reported_at is None:
        attempt.reported_at = datetime.now(timezone.utc)
        db.commit()
        background_tasks.add_task(
            job_service.notify_admin_attempt, attempt.id, request.headers.get("user-agent", ""),
        )
    return {"success": True}
