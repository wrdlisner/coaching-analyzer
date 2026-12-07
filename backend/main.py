"""FastAPI application entry point"""

import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Add parent directory to sys.path so we can import from modules/
sys.path.insert(0, str(Path(__file__).parent.parent))

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from pathlib import Path
from sqlalchemy import text
from database import engine, Base, SessionLocal
import models  # noqa: F401 - ensure models are registered
import job_service
import pass_service
import reminder_service

from routers import (
    auth, auth_google, analyze, sessions, feedback, admin, notices, manager, payments, mentors, insights,
    email_prefs,
)

# uvicorn起動前のimport時ログ（CORS設定等）も出力されるようにする
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(title="Coaching Analyzer API", version="1.4.0")

# CORS middleware
# Note: allow_credentials=True requires explicit origins (not "*")
# FRONTEND_URL 環境変数で本番フロントエンドURLを追加できる
ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
frontend_url = os.getenv("FRONTEND_URL")
if frontend_url:
    # カンマ区切りで複数のURLを指定可能（例: https://foo.railway.app,https://bar.com）
    for url in frontend_url.split(","):
        url = url.strip().rstrip("/")
        if url:
            ALLOWED_ORIGINS.append(url)

logger.info(f"CORS allowed origins: {ALLOWED_ORIGINS}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(auth.router)
app.include_router(auth_google.router)
app.include_router(analyze.router)
app.include_router(sessions.router)
app.include_router(feedback.router)
app.include_router(admin.router)
app.include_router(notices.router)
app.include_router(manager.router)
app.include_router(payments.router)
app.include_router(mentors.router)
app.include_router(insights.router)
app.include_router(email_prefs.router)


def delete_expired_sessions():
    """期限切れセッションを削除する（毎日深夜2時に実行）"""
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        expired_ids = [
            row[0]
            for row in db.query(models.Session.id).filter(
                models.Session.expires_at != None,
                models.Session.expires_at <= now,
            ).all()
        ]
        if expired_ids:
            # FK制約があるため、子レコード（フィードバック・分析ジョブ）を先に処理する
            db.query(models.AnalysisJob).filter(
                models.AnalysisJob.session_id.in_(expired_ids)
            ).update({models.AnalysisJob.session_id: None}, synchronize_session=False)
            db.query(models.Feedback).filter(
                models.Feedback.session_id.in_(expired_ids)
            ).delete(synchronize_session=False)
            db.query(models.Session).filter(
                models.Session.id.in_(expired_ids)
            ).delete(synchronize_session=False)
            db.commit()
            logger.info(f"期限切れセッション {len(expired_ids)} 件を削除しました")
    except Exception as e:
        logger.error(f"セッション自動削除エラー: {e}")
        db.rollback()
    finally:
        db.close()


def delete_stale_auth_tickets():
    """期限切れ・使用済みのGoogleログイン用チケットを削除する（毎日深夜2時15分に実行）"""
    db = SessionLocal()
    try:
        count = auth_google.delete_stale_auth_tickets(db)
        if count:
            logger.info(f"期限切れ・使用済みのログインチケット {count} 件を削除しました")
    except Exception as e:
        logger.error(f"ログインチケット削除エラー: {e}")
        db.rollback()
    finally:
        db.close()


def _fail_stale_jobs():
    """再デプロイ・クラッシュで中断されたジョブをfailedにし、クレジットを返却する(起動時)。

    バックグラウンドタスクはプロセスと共に消えるため、起動時点で
    pending/processingのまま残っているジョブは再開不能。
    返却数・文言・メール送信は job_service に集めてある。
    """
    job_service.fail_interrupted_jobs()


def sweep_stuck_jobs():
    """止まったジョブの打ち切りと、放置されたアップロード試行の掃除(10分おき)"""
    job_service.fail_interrupted_jobs(older_than_minutes=job_service.job_stuck_minutes())
    job_service.mark_abandoned_attempts()


def send_onboarding_reminders():
    """未分析の人への登録翌日・3日後の案内メール(1日1回)。

    ONBOARDING_REMINDERS_ENABLED と REMINDER_SIGNUP_SINCE が設定されるまでは何も送らない。
    """
    reminder_service.send_onboarding_reminders()


def send_pass_expiry_notices():
    """期間パスの期限前メール(1日1回)。PASS_EXPIRY_EMAILS_ENABLED が入るまでは何も送らない"""
    pass_service.send_expiry_notices()


def _backfill_first_analysis_at():
    """users.first_analysis_at が空の既存ユーザーを、残っている記録から埋める。

    sessions.created_at と、完了した analysis_jobs の updated_at のうち最も古いものを入れる。
    first_analysis_at IS NULL の行だけが対象なので、何度走っても結果は同じ。
    どちらの記録も無く credits の消費記録だけがある人は、ここでは埋めない
    (scripts/backfill_first_analysis_from_credits.py で一覧を確認してから埋める)。
    """
    sql = """
        UPDATE users u SET first_analysis_at = x.first_at
        FROM (
            SELECT user_id, min(t) AS first_at FROM (
                SELECT user_id, created_at AS t FROM sessions
                UNION ALL
                SELECT user_id, updated_at AS t FROM analysis_jobs WHERE status = 'completed'
            ) s GROUP BY user_id
        ) x
        WHERE u.id = x.user_id AND u.first_analysis_at IS NULL
    """
    with engine.connect() as conn:
        try:
            result = conn.execute(text(sql))
            conn.commit()
            if result.rowcount:
                logger.info(f"first_analysis_at を {result.rowcount} 人分埋めました")
        except Exception as e:
            conn.rollback()
            logger.error(f"first_analysis_at の埋め戻しエラー: {e}")


def _run_migrations():
    """既存テーブルへのカラム追加（create_allでは対応できないため手動で実行）"""
    migrations = [
        "ALTER TABLE users ADD COLUMN referral_code VARCHAR(20) UNIQUE",
        "ALTER TABLE users ADD COLUMN referred_by UUID REFERENCES users(id)",
        "ALTER TABLE users ADD COLUMN role VARCHAR(20) NOT NULL DEFAULT 'user'",
        "ALTER TABLE users ADD COLUMN mentor_status VARCHAR(20) NOT NULL DEFAULT 'none'",
        "ALTER TABLE mentors ADD COLUMN session_duration_minutes INTEGER",
        "ALTER TABLE mentors ADD COLUMN session_price_jpy INTEGER",
        "ALTER TABLE password_reset_tokens ADD COLUMN used_at TIMESTAMP",
        "ALTER TABLE password_reset_tokens DROP COLUMN IF EXISTS used",
        "ALTER TYPE credit_reason_enum ADD VALUE IF NOT EXISTS 'refund'",
        "ALTER TYPE credit_reason_enum ADD VALUE IF NOT EXISTS 'referral'",
        "ALTER TYPE credit_reason_enum ADD VALUE IF NOT EXISTS 'purchase'",
        "ALTER TABLE coupons ADD COLUMN reserved_until TIMESTAMP",
        "ALTER TABLE sessions ADD COLUMN evaluation_mode VARCHAR(16)",
        "ALTER TABLE sessions ADD COLUMN engine_version VARCHAR(16)",
        "ALTER TABLE sessions ADD COLUMN transcript_json JSON",
        # Googleログイン対応の下準備(設計書② P1)
        "ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL",
        "ALTER TABLE users ADD COLUMN email_verified_at TIMESTAMP",
        "ALTER TABLE users ADD COLUMN signup_method VARCHAR(16) NOT NULL DEFAULT 'password'",
        # メールアドレスは小文字で統一する(2026-10-16 本番で大文字小文字違いの重複0件を確認済み)
        "UPDATE users SET email = lower(email) WHERE email <> lower(email)",
        # 初回分析までの導線(A): 失敗表示・完了メール・アップロード試行の計測
        "ALTER TABLE users ADD COLUMN first_analysis_at TIMESTAMP",
        "ALTER TABLE analysis_jobs ADD COLUMN analysis_tier VARCHAR(16)",
        "ALTER TABLE analysis_jobs ADD COLUMN stage VARCHAR(16)",
        "ALTER TABLE analysis_jobs ADD COLUMN original_filename VARCHAR(255)",
        "ALTER TABLE analysis_jobs ADD COLUMN file_size_bytes BIGINT",
        "ALTER TABLE analysis_jobs ADD COLUMN notified_at TIMESTAMP",
        "ALTER TABLE analysis_jobs ADD COLUMN dismissed_at TIMESTAMP",
        "ALTER TABLE analysis_jobs ADD COLUMN reported_at TIMESTAMP",
        "ALTER TABLE analysis_jobs ADD COLUMN refunded_credits INTEGER",
        # 初回分析までの導線(D): ご案内メールの配信停止(email_log テーブルは create_all で作られる)
        "ALTER TABLE users ADD COLUMN email_optout_at TIMESTAMP",
        # パック価格の改定: 購入時の実支払額を残す(売上の集計用)
        "ALTER TABLE credits ADD COLUMN amount_jpy INTEGER",
        # 90日パス: 分析を何で払ったか(passes テーブルは create_all で作られる)
        "ALTER TABLE analysis_jobs ADD COLUMN paid_with VARCHAR(16)",
        "ALTER TABLE analysis_jobs ADD COLUMN pass_id UUID REFERENCES passes(id)",
        "ALTER TABLE analysis_jobs ADD COLUMN cost_units INTEGER",
        # E2 の再案内: お詫びのクレジット付与(登録特典の bonus・購入の purchase と分けて記録する)。
        # enum の値の追加は、索引を作る前に確定させる(同じトランザクションでは新しい値を使えない)
        "ALTER TYPE credit_reason_enum ADD VALUE IF NOT EXISTS 'apology'",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_credits_apology_user ON credits (user_id) WHERE reason = 'apology'",
    ]
    with engine.connect() as conn:
        for sql in migrations:
            try:
                conn.execute(text(sql))
                conn.commit()
                logger.info(f"Migration applied: {sql}")
            except Exception:
                conn.rollback()  # 既にカラムが存在する場合はスキップ

    # referral_codeが未設定の既存ユーザーにコードを付与
    import random
    import string
    db = SessionLocal()
    try:
        users_without_code = db.query(models.User).filter(models.User.referral_code == None).all()
        for user in users_without_code:
            chars = string.ascii_uppercase + string.digits
            for _ in range(20):
                code = "".join(random.choices(chars, k=8))
                if not db.query(models.User).filter(models.User.referral_code == code).first():
                    user.referral_code = code
                    break
        if users_without_code:
            db.commit()
            logger.info(f"既存ユーザー {len(users_without_code)} 件に紹介コードを付与しました")
    except Exception as e:
        logger.error(f"紹介コード付与エラー: {e}")
        db.rollback()
    finally:
        db.close()


@app.on_event("startup")
def startup():
    """Create all database tables on startup"""
    Base.metadata.create_all(bind=engine)
    _run_migrations()
    _backfill_first_analysis_at()
    _fail_stale_jobs()

    scheduler = BackgroundScheduler()
    scheduler.add_job(delete_expired_sessions, "cron", hour=2, minute=0)
    scheduler.add_job(delete_stale_auth_tickets, "cron", hour=2, minute=15)
    # 重なって走らないようにする(1回の実行が長引いても次の回は待たせず飛ばす)
    scheduler.add_job(sweep_stuck_jobs, "interval", minutes=10, max_instances=1, coalesce=True)
    # ご案内メール: 毎日 00:30 UTC(9:30 JST)。送信のスイッチが入るまでは何もしない
    scheduler.add_job(
        send_onboarding_reminders, "cron", hour=0, minute=30, timezone="UTC",
        max_instances=1, coalesce=True,
    )
    # パスの期限前メール: 毎日 00:40 UTC(9:40 JST)。送信のスイッチが入るまでは何もしない
    scheduler.add_job(
        send_pass_expiry_notices, "cron", hour=0, minute=40, timezone="UTC",
        max_instances=1, coalesce=True,
    )
    scheduler.start()
    logger.info("自動削除スケジューラを起動しました（毎日 02:00 UTC）")


@app.get("/")
def root():
    return {"status": "ok", "message": "Coaching Analyzer API"}
