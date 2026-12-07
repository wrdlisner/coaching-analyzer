"""未分析の人へのご案内メール(リマインド)の宛先選びと送信

種別(email_log.kind):
  first_analysis_d1    (R1) REMINDER_SIGNUP_SINCE 以降に登録し、登録から24時間以上たっても未分析の人。自動
  first_analysis_d3    (R2) 同上で、登録から72時間以上・R1送信から48時間以上たっても未分析の人。自動
  reactivation_untried (E1) それより前に登録し、未分析で、試した記録が1件も無い人。管理者が手動で1回
  reactivation_failed  (E2) 同上で、ジョブまたはアップロード試行の記録がある人。管理者が手動で1回

共通の条件(1つでも外れたら送らない):
  - 未分析(users.first_analysis_at IS NULL)。分析が完了したら、以後は一切送らない
  - 配信停止していない(users.email_optout_at IS NULL)、管理者ではない
  - 処理中のジョブが無い(ある人には、その回は送らない)
  - credits に「分析で消費した記録が、返却の記録より多い」人ではない
    (ジョブ記録の導入前に分析した人。first_analysis_at を埋めるまでの安全策)
  - 同じ人に同じ種別は1回だけ(email_log の一意制約)

お詫びのクレジット(E2 だけ):
  - E2 の宛先で保有クレジットが0の人には、送る直前に1クレジットを付与し、本文でそのことを伝える
  - credits には reason='apology' で記録する(登録特典の bonus、購入の purchase と分ける)
  - 1人1回だけ。付与のあとで送信に失敗しても、再実行では付与せず、同じ文面で送り直す

送信のスイッチ(既定はどちらも送らない。email_utils.py 参照):
  自動(R1・R2): ONBOARDING_REMINDERS_ENABLED=true かつ REMINDER_SIGNUP_SINCE が設定済み
  手動(E1・E2): REACTIVATION_EMAILS_ENABLED=true(宛先の一覧を見るだけなら不要)
"""

import hashlib
import hmac
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

import auth as auth_utils
import email_utils
import models
import reminder_emails
from database import SessionLocal
from job_service import ACTIVE_STATUSES
from reminder_emails import KIND_E1, KIND_E2, KIND_R1, KIND_R2
from user_service import SIGNUP_BONUS_CREDITS

logger = logging.getLogger(__name__)

# 自動送信の1回の実行で送る上限
AUTO_SEND_LIMIT = 50
# 手動送信(E1・E2)の1回の実行で送る上限の既定値
REACTIVATION_DEFAULT_LIMIT = 100
# R1: 登録からこの時間がたったら送る / R2: 登録からこの時間、かつR1からこの時間がたったら送る
R1_AFTER = timedelta(hours=24)
R2_AFTER = timedelta(hours=72)
R2_AFTER_R1 = timedelta(hours=48)
# 続けて送るときの間隔(メール送信サービスの毎秒の上限に当たらないようにする)
SEND_INTERVAL_SECONDS = 0.6
# E2 のお詫びのクレジット(credits.reason と付与数。文面の「1回分」と合わせる)
APOLOGY_REASON = "apology"
APOLOGY_CREDITS = 1
# 一覧(dry_run)に出す、お詫びのクレジットの扱い
APOLOGY_WILL_GRANT = "付与する"       # 保有0。送信時に付与する
APOLOGY_GRANTED = "付与済み"          # 前の実行で付与したが、メールは送れていない(付与せず送り直す)
APOLOGY_NOT_NEEDED = "対象外"         # 保有1以上。付与しない


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def signup_since() -> Optional[datetime]:
    """REMINDER_SIGNUP_SINCE を日時として読む。未設定・読めない値なら None(自動送信は動かない)"""
    raw = (os.getenv("REMINDER_SIGNUP_SINCE") or "").strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        logger.error(f"REMINDER_SIGNUP_SINCE を日時として読めません: {raw!r}")
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


# ---------------------------------------------------------------------------
# 配信停止リンクの署名
# ログイン用のJWTとは別の形式・別の鍵にする(メールに載る文字列でログインできないようにする)
# ---------------------------------------------------------------------------

def _unsubscribe_key() -> bytes:
    return hmac.new(
        auth_utils.SECRET_KEY.encode("utf-8"), b"coachmark:email-unsubscribe:v1", hashlib.sha256
    ).digest()


def unsubscribe_signature(user_id) -> str:
    return hmac.new(_unsubscribe_key(), str(user_id).encode("utf-8"), hashlib.sha256).hexdigest()


def verify_unsubscribe(user_id: str, signature: str) -> bool:
    if not user_id or not signature:
        return False
    try:
        canonical = str(UUID(str(user_id)))
    except ValueError:
        return False
    return hmac.compare_digest(unsubscribe_signature(canonical), str(signature))


def unsubscribe_page_url(user_id) -> str:
    query = urlencode({"u": str(user_id), "sig": unsubscribe_signature(user_id)})
    return f"{email_utils.frontend_url()}/unsubscribe?{query}"


def unsubscribe_api_url(user_id) -> Optional[str]:
    """メールソフトの「配信停止」ボタンが直接POSTする先。API_PUBLIC_URL が未設定なら None"""
    base = email_utils.api_public_url()
    if not base:
        return None
    query = urlencode({"u": str(user_id), "sig": unsubscribe_signature(user_id)})
    return f"{base}/api/email/unsubscribe?{query}"


# ---------------------------------------------------------------------------
# 宛先選び
# ---------------------------------------------------------------------------

def _analysis_evidence_user_ids(db):
    """credits に「分析で消費した記録が、返却の記録より多い」人(分析が完了した形跡がある人)"""
    analysis_n = func.count().filter(models.Credit.reason == "analysis")
    refund_n = func.count().filter(models.Credit.reason == "refund")
    return (
        db.query(models.Credit.user_id)
        .group_by(models.Credit.user_id)
        .having(analysis_n > refund_n)
    )


def _unanalyzed_query(db):
    """未分析で、配信停止しておらず、管理者でもない人(処理中のジョブと消費記録は見ない)"""
    return db.query(models.User).filter(
        models.User.first_analysis_at.is_(None),
        models.User.email_optout_at.is_(None),
        models.User.is_admin.is_(False),
    )


def _eligible_query(db):
    """共通の条件をすべて満たす人"""
    active = db.query(models.AnalysisJob.user_id).filter(models.AnalysisJob.status.in_(ACTIVE_STATUSES))
    return _unanalyzed_query(db).filter(
        ~models.User.id.in_(active),
        ~models.User.id.in_(_analysis_evidence_user_ids(db)),
    )


def _logged(db, kinds=None):
    """送信記録がある人のID。kinds を省くと、種別を問わず1通でも送った人"""
    q = db.query(models.EmailLog.user_id)
    if kinds:
        q = q.filter(models.EmailLog.kind.in_(kinds))
    return q


def _r1_candidates(db, now: datetime, since: datetime, limit: int) -> list:
    return (
        _eligible_query(db)
        .filter(
            models.User.created_at >= since,
            models.User.created_at <= now - R1_AFTER,
            ~models.User.id.in_(_logged(db, [KIND_R1, KIND_R2])),
        )
        .order_by(models.User.created_at.asc())
        .limit(limit)
        .all()
    )


def _r2_candidates(db, now: datetime, since: datetime, limit: int) -> list:
    r1_old_enough = db.query(models.EmailLog.user_id).filter(
        models.EmailLog.kind == KIND_R1,
        models.EmailLog.sent_at <= now - R2_AFTER_R1,
    )
    return (
        _eligible_query(db)
        .filter(
            models.User.created_at >= since,
            models.User.created_at <= now - R2_AFTER,
            models.User.id.in_(r1_old_enough),
            ~models.User.id.in_(_logged(db, [KIND_R2])),
        )
        .order_by(models.User.created_at.asc())
        .limit(limit)
        .all()
    )


def _tried_user_ids(db) -> set:
    """ジョブまたはアップロード試行の記録が1件でもある人"""
    ids = {row[0] for row in db.query(models.AnalysisJob.user_id).distinct()}
    ids |= {row[0] for row in db.query(models.UploadAttempt.user_id).distinct()}
    return ids


def reactivation_candidates(db, registered_before: datetime) -> dict:
    """E1・E2 の宛先と、対象から外した人を返す(送信はしない)。

    targets:  [(user, kind)] 登録の古い順
    excluded: [(user, 理由)] 未分析の扱いだが送らない人(航平が一覧で確認するため)
    """
    already = _logged(db)  # 種別を問わず、ご案内メールを1通でも送った人には送らない
    base = (
        _unanalyzed_query(db)
        .filter(models.User.created_at < registered_before, ~models.User.id.in_(already))
        .order_by(models.User.created_at.asc())
    )
    active_ids = {
        row[0] for row in
        db.query(models.AnalysisJob.user_id).filter(models.AnalysisJob.status.in_(ACTIVE_STATUSES))
    }
    evidence_ids = {row[0] for row in _analysis_evidence_user_ids(db)}
    tried_ids = _tried_user_ids(db)

    targets, excluded = [], []
    for user in base.all():
        if user.id in active_ids:
            excluded.append((user, "処理中の分析がある"))
        elif user.id in evidence_ids:
            excluded.append((user, "クレジットの消費記録がある(分析済みの可能性)"))
        else:
            targets.append((user, KIND_E2 if user.id in tried_ids else KIND_E1))
    return {"targets": targets, "excluded": excluded}


# ---------------------------------------------------------------------------
# お詫びのクレジット(E2)
# ---------------------------------------------------------------------------

def _apology_status(kind: str, credits: int, already_granted: bool) -> Optional[str]:
    """お詫びのクレジットの扱い。E2 以外は None(一覧と送信で同じ判定を使う)"""
    if kind != KIND_E2:
        return None
    if already_granted:
        return APOLOGY_GRANTED
    if credits == 0:
        return APOLOGY_WILL_GRANT
    return APOLOGY_NOT_NEEDED


def _apology_granted_user_ids(db) -> set:
    return {
        row[0] for row in
        db.query(models.Credit.user_id).filter(models.Credit.reason == APOLOGY_REASON)
    }


def _ensure_apology_credit(db, user) -> bool:
    """E2 を送る直前に呼ぶ。本文に「お詫びとして追加しました」と書く人なら True。

    保有0で未付与の人には、ここで1クレジットを付与して確定する。
    付与済みの人(前の実行で付与したが送れなかった人)には、付与せず True を返す。
    """
    already = (
        db.query(models.Credit.id)
        .filter(models.Credit.user_id == user.id, models.Credit.reason == APOLOGY_REASON)
        .first() is not None
    )
    status = _apology_status(KIND_E2, user.credits, already)
    if status == APOLOGY_GRANTED:
        return True
    if status != APOLOGY_WILL_GRANT:
        return False

    try:
        # 読んだあとに保有が増えていたら(購入など)付与しない
        updated = (
            db.query(models.User)
            .filter(models.User.id == user.id, models.User.credits == 0)
            .update({models.User.credits: models.User.credits + APOLOGY_CREDITS}, synchronize_session=False)
        )
        if not updated:
            db.rollback()
            db.refresh(user)
            return False
        db.add(models.Credit(user_id=user.id, amount=APOLOGY_CREDITS, reason=APOLOGY_REASON))
        db.commit()
        logger.info(f"お詫びのクレジットを付与: user={user.id}")
    except IntegrityError:
        # 別の実行が先に付与した(一意索引 uq_credits_apology_user)。こちらの加算は取り消される
        db.rollback()
    db.refresh(user)
    return True


# ---------------------------------------------------------------------------
# 送信
# ---------------------------------------------------------------------------

def _send_one(db, user_id, kind: str, now: Optional[datetime] = None) -> bool:
    """1人に1通送る。先に送信記録を入れ、送れなかったら記録を消す(次の回に再試行できる)"""
    log = models.EmailLog(user_id=user_id, kind=kind, sent_at=now or utcnow())
    db.add(log)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()  # 同じ種別を送信済み(または別の実行が先に取った)
        return False
    log_id = log.id

    sent = False
    try:
        user = db.query(models.User).filter(models.User.id == user_id).first()
        # 記録を入れるまでの間に状況が変わっていたら送らない
        if user is not None and user.first_analysis_at is None and user.email_optout_at is None:
            # 付与に失敗したら例外で抜け、送らない(「追加しました」と書いたメールだけが届くのを防ぐ)
            apology = _ensure_apology_credit(db, user) if kind == KIND_E2 else False
            sent = reminder_emails.send(
                kind, user.email, user.name, user.credits, SIGNUP_BONUS_CREDITS,
                unsubscribe_url=unsubscribe_page_url(user.id),
                one_click_url=unsubscribe_api_url(user.id),
                apology_credit=apology,
            )
    except Exception:
        logger.error(f"ご案内メールの送信に失敗: user={user_id} kind={kind}", exc_info=True)
        db.rollback()

    if not sent:
        db.query(models.EmailLog).filter(models.EmailLog.id == log_id).delete(synchronize_session=False)
        db.commit()
    return sent


def _send_batch(db, pairs: list, now: Optional[datetime] = None) -> dict:
    """[(user_id, kind)] を順に送る。種別ごとの送信数と、送れなかった数を返す"""
    sent = {}
    failed = 0
    for i, (user_id, kind) in enumerate(pairs):
        if i and SEND_INTERVAL_SECONDS:
            time.sleep(SEND_INTERVAL_SECONDS)
        if _send_one(db, user_id, kind, now):
            sent[kind] = sent.get(kind, 0) + 1
        else:
            failed += 1
    return {"sent": sent, "failed": failed}


def send_onboarding_reminders(now: Optional[datetime] = None) -> dict:
    """R1・R2 を送る(1日1回、スケジューラから呼ぶ)。送った数を種別ごとに返す"""
    if not email_utils.onboarding_reminders_enabled():
        return {}
    since = signup_since()
    if since is None:
        logger.warning("REMINDER_SIGNUP_SINCE が未設定のため、ご案内メールの自動送信を行いません")
        return {}
    now = now or utcnow()

    db = SessionLocal()
    try:
        # 上限に達したときに2通目が後回しにならないよう、R2 を先に取る
        r2 = _r2_candidates(db, now, since, AUTO_SEND_LIMIT)
        r1 = _r1_candidates(db, now, since, AUTO_SEND_LIMIT - len(r2)) if len(r2) < AUTO_SEND_LIMIT else []
        pairs = [(u.id, KIND_R2) for u in r2] + [(u.id, KIND_R1) for u in r1]
        result = _send_batch(db, pairs, now)
        logger.info(
            "ご案内メールの自動送信: "
            f"R1={result['sent'].get(KIND_R1, 0)} R2={result['sent'].get(KIND_R2, 0)} "
            f"送れなかった数={result['failed']}"
        )
        return result["sent"]
    except Exception:
        logger.error("ご案内メールの自動送信でエラー", exc_info=True)
        db.rollback()
        return {}
    finally:
        db.close()


def run_reactivation(db, dry_run: bool, limit: int, registered_before: Optional[datetime] = None) -> dict:
    """E1・E2 の宛先を出す。dry_run が False のときだけ送る(スイッチの確認は呼び出し側で行う)"""
    cutoff = registered_before or signup_since() or utcnow()
    found = reactivation_candidates(db, cutoff)
    apology_ids = _apology_granted_user_ids(db)

    def row(user, kind=None, reason=None):
        data = {
            "user_id": str(user.id),
            "email": user.email,
            "name": user.name,
            "registered_at": user.created_at,
            "credits": user.credits,
        }
        if kind:
            data["kind"] = kind
            data["label"] = reminder_emails.KIND_LABELS[kind]
            data["apology_credit"] = _apology_status(kind, user.credits, user.id in apology_ids)
        if reason:
            data["reason"] = reason
        return data

    targets = [row(u, kind=k) for u, k in found["targets"]]
    excluded = [row(u, reason=r) for u, r in found["excluded"]]
    result = {
        "dry_run": dry_run,
        "registered_before": cutoff,
        "targets": targets,
        "excluded": excluded,
        "sent": {},
        "failed": 0,
    }
    if dry_run:
        return result

    pairs = [(u.id, k) for u, k in found["targets"][:limit]]
    batch = _send_batch(db, pairs)
    result["sent"] = {reminder_emails.KIND_LABELS[k]: n for k, n in batch["sent"].items()}
    result["failed"] = batch["failed"]
    logger.info(f"再案内メールの送信: {result['sent']} 送れなかった数={result['failed']}")
    return result
