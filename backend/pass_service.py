"""期間パス(ICF試験対策 90日パス)の共通処理: 有効なパスの検索、分析での消費と戻し、期限前メール。

有効なパス = starts_at <= now < ends_at かつ analysis_used < analysis_limit。
複数あれば ends_at が早いものから使う。価格・期間・上限の設定値は pricing.py から読む。
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from uuid import UUID

from sqlalchemy import func

import email_utils
import models
import pricing
from database import SessionLocal

logger = logging.getLogger(__name__)

# 期限前メールを送る時期(終了まで、この日数以内)
EXPIRY_NOTICE_DAYS = 7


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def active_passes(db, user_id, now: Optional[datetime] = None) -> List[models.Pass]:
    """有効なパスを、終了が早い順に返す"""
    now = now or utcnow()
    return (
        db.query(models.Pass)
        .filter(
            models.Pass.user_id == user_id,
            models.Pass.starts_at <= now,
            models.Pass.ends_at > now,
            models.Pass.analysis_used < models.Pass.analysis_limit,
        )
        .order_by(models.Pass.ends_at, models.Pass.created_at)
        .all()
    )


def get_active_pass(db, user_id, now: Optional[datetime] = None) -> Optional[models.Pass]:
    passes = active_passes(db, user_id, now)
    return passes[0] if passes else None


def consume(db, user_id, cost: int, now: Optional[datetime] = None) -> Optional[UUID]:
    """有効なパスから cost 回分を消費する。払えたらそのパスのID、払えなければ None。

    残りの確認と加算を1つの UPDATE で行う(同時アップロードで上限を超えないように。
    クレジットの減算と同じ考え方)。コミットは呼び出し側で行う。
    """
    now = now or utcnow()
    candidates = (
        db.query(models.Pass.id)
        .filter(
            models.Pass.user_id == user_id,
            models.Pass.starts_at <= now,
            models.Pass.ends_at > now,
            models.Pass.analysis_used + cost <= models.Pass.analysis_limit,
        )
        .order_by(models.Pass.ends_at, models.Pass.created_at)
        .all()
    )
    for (pass_id,) in candidates:
        updated = (
            db.query(models.Pass)
            .filter(
                models.Pass.id == pass_id,
                models.Pass.ends_at > now,
                models.Pass.analysis_used + cost <= models.Pass.analysis_limit,
            )
            .update({models.Pass.analysis_used: models.Pass.analysis_used + cost}, synchronize_session=False)
        )
        if updated == 1:
            return pass_id
    return None


def restore(db, pass_id, units: int) -> None:
    """分析が失敗したとき、消費した回数分をパスに戻す。コミットは呼び出し側で行う"""
    db.query(models.Pass).filter(models.Pass.id == pass_id).update(
        {models.Pass.analysis_used: func.greatest(models.Pass.analysis_used - units, 0)},
        synchronize_session=False,
    )


# ---------------------------------------------------------------------------
# 期限前メール(1日1回)
# ---------------------------------------------------------------------------

def send_expiry_notices(now: Optional[datetime] = None) -> int:
    """終了まで7日以内で、まだ知らせていないパスの持ち主に案内を1通送る。送った数を返す。

    回数を使い切ったパスには送らない(もう使えないため)。
    送る前に expiry_notified_at を入れ(二重送信の防止)、送信に失敗したら外す。
    """
    if not email_utils.pass_expiry_emails_enabled():
        return 0
    now = now or utcnow()
    db = SessionLocal()
    sent_count = 0
    try:
        targets = (
            db.query(models.Pass.id)
            .filter(
                models.Pass.ends_at > now,
                models.Pass.ends_at <= now + timedelta(days=EXPIRY_NOTICE_DAYS),
                models.Pass.expiry_notified_at == None,  # noqa: E711
                models.Pass.analysis_used < models.Pass.analysis_limit,
            )
            .order_by(models.Pass.ends_at)
            .all()
        )
        for (pass_id,) in targets:
            claimed = (
                db.query(models.Pass)
                .filter(models.Pass.id == pass_id, models.Pass.expiry_notified_at == None)  # noqa: E711
                .update({models.Pass.expiry_notified_at: now}, synchronize_session=False)
            )
            db.commit()
            if not claimed:
                continue
            p = db.query(models.Pass).filter(models.Pass.id == pass_id).first()
            user = db.query(models.User).filter(models.User.id == p.user_id).first() if p else None
            sent = False
            if p is not None and user is not None:
                try:
                    sent = email_utils.send_pass_expiry_email(
                        user.email,
                        user.name,
                        pass_name=pricing.PASS_NAME,
                        ends_at=p.ends_at,
                        analysis_remaining=p.analysis_remaining,
                        dashboard_url=f"{email_utils.frontend_url()}/dashboard",
                    )
                except Exception:
                    logger.error(f"[pass {pass_id}] 期限前メールの送信に失敗", exc_info=True)
            if sent:
                sent_count += 1
            else:
                db.query(models.Pass).filter(models.Pass.id == pass_id).update(
                    {models.Pass.expiry_notified_at: None}, synchronize_session=False
                )
                db.commit()
    except Exception:
        logger.error("パスの期限前メールの処理に失敗", exc_info=True)
        db.rollback()
    finally:
        db.close()
    if sent_count:
        logger.info(f"パスの期限前メールを {sent_count} 通送りました")
    return sent_count
