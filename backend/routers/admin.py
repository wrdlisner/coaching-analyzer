"""Admin router: user management (admin only)"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import func, cast, Date
from typing import List, Optional
from datetime import date, datetime, timedelta, timezone

import models
import schemas
import auth as auth_utils
import email_utils
import reminder_service
from database import get_db
from email_utils import send_mentor_approved_email, send_mentor_rejected_email

router = APIRouter(prefix="/api/admin", tags=["admin"])


def require_admin(current_user: models.User = Depends(auth_utils.get_current_user)) -> models.User:
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="管理者権限が必要です",
        )
    return current_user


@router.get("/users", response_model=List[schemas.AdminUserResponse])
def list_users(
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    counts = dict(
        db.query(models.Session.user_id, func.count(models.Session.id))
        .group_by(models.Session.user_id)
        .all()
    )
    users = db.query(models.User).order_by(models.User.created_at.desc()).all()
    result = []
    for u in users:
        d = schemas.AdminUserResponse.model_validate(u)
        d.analysis_count = counts.get(u.id, 0)
        result.append(d)
    return result


@router.patch("/users/{user_id}/credits")
def update_user_credits(
    user_id: str,
    body: schemas.UpdateCreditsRequest,
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="ユーザーが見つかりません")
    user.credits += body.amount
    credit = models.Credit(user_id=user.id, amount=body.amount, reason="bonus")
    db.add(credit)
    db.commit()
    db.refresh(user)
    return {"user_id": str(user.id), "new_credits": user.credits}


@router.get("/feedbacks", response_model=List[schemas.AdminFeedbackResponse])
def list_feedbacks(
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(models.Feedback, models.User.name, models.User.email)
        .join(models.Session, models.Feedback.session_id == models.Session.id)
        .join(models.User, models.Session.user_id == models.User.id)
        .order_by(models.Feedback.created_at.desc())
        .all()
    )
    return [
        schemas.AdminFeedbackResponse(
            id=fb.id,
            session_id=fb.session_id,
            user_name=name,
            user_email=email,
            satisfaction=fb.satisfaction,
            accuracy=fb.accuracy,
            comment=fb.comment,
            created_at=fb.created_at,
        )
        for fb, name, email in rows
    ]


@router.get("/trends", response_model=List[schemas.TrendDataPoint])
def get_trends(
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    today = date.today()
    start = today - timedelta(days=29)

    session_rows = (
        db.query(
            cast(models.Session.created_at, Date).label("day"),
            func.count(models.Session.id).label("cnt"),
            func.avg(models.Session.avg_score).label("avg_score"),
        )
        .filter(models.Session.created_at >= start)
        .group_by(cast(models.Session.created_at, Date))
        .all()
    )
    session_map = {
        str(r.day): {
            "count": r.cnt,
            "avg_score": float(r.avg_score) if r.avg_score is not None else None,
        }
        for r in session_rows
    }

    feedback_rows = (
        db.query(
            cast(models.Feedback.created_at, Date).label("day"),
            func.avg(models.Feedback.satisfaction).label("avg_sat"),
            func.avg(models.Feedback.accuracy).label("avg_acc"),
        )
        .filter(models.Feedback.created_at >= start)
        .group_by(cast(models.Feedback.created_at, Date))
        .all()
    )
    feedback_map = {
        str(r.day): {
            "avg_satisfaction": float(r.avg_sat) if r.avg_sat is not None else None,
            "avg_accuracy": float(r.avg_acc) if r.avg_acc is not None else None,
        }
        for r in feedback_rows
    }

    result = []
    for i in range(30):
        d = str(start + timedelta(days=i))
        s = session_map.get(d, {})
        f = feedback_map.get(d, {})
        result.append(
            schemas.TrendDataPoint(
                date=d,
                analysis_count=s.get("count", 0),
                avg_score=s.get("avg_score"),
                avg_satisfaction=f.get("avg_satisfaction"),
                avg_accuracy=f.get("avg_accuracy"),
            )
        )
    return result


@router.patch("/users/{user_id}/toggle-admin")
def toggle_admin(
    user_id: str,
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="ユーザーが見つかりません")
    user.is_admin = not user.is_admin
    db.commit()
    return {"user_id": str(user.id), "is_admin": user.is_admin}


# ---- Notices CRUD ----

@router.get("/notices", response_model=List[schemas.NoticeResponse])
def list_notices(
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return db.query(models.Notice).order_by(models.Notice.created_at.desc()).all()


@router.post("/notices", response_model=schemas.NoticeResponse)
def create_notice(
    body: schemas.NoticeCreateRequest,
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    # 公開フラグONで日時未指定の場合は現在時刻を設定する
    # （published_atがNULLだと /api/notices/latest の published_at <= now に一致せず表示されない）
    published_at = body.published_at
    if body.is_published and published_at is None:
        published_at = datetime.now(timezone.utc)

    notice = models.Notice(
        title=body.title,
        body=body.body,
        published_at=published_at,
        is_published=body.is_published,
    )
    db.add(notice)
    db.commit()
    db.refresh(notice)
    return notice


@router.put("/notices/{notice_id}", response_model=schemas.NoticeResponse)
def update_notice(
    notice_id: str,
    body: schemas.NoticeUpdateRequest,
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    notice = db.query(models.Notice).filter(models.Notice.id == notice_id).first()
    if not notice:
        raise HTTPException(status_code=404, detail="お知らせが見つかりません")
    if body.title is not None:
        notice.title = body.title
    if body.body is not None:
        notice.body = body.body
    if body.published_at is not None:
        notice.published_at = body.published_at
    if body.is_published is not None:
        notice.is_published = body.is_published
    # 公開状態で日時未設定なら現在時刻を補完する（createと同じ理由）
    if notice.is_published and notice.published_at is None:
        notice.published_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(notice)
    return notice


@router.delete("/notices/{notice_id}", response_model=schemas.SuccessResponse)
def delete_notice(
    notice_id: str,
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    notice = db.query(models.Notice).filter(models.Notice.id == notice_id).first()
    if not notice:
        raise HTTPException(status_code=404, detail="お知らせが見つかりません")
    db.delete(notice)
    db.commit()
    return {"success": True}


# ---- Mentor management ----

@router.get("/mentors", response_model=List[schemas.AdminMentorResponse])
def list_admin_mentors(
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(models.Mentor, models.User)
        .join(models.User, models.Mentor.user_id == models.User.id)
        .order_by(models.Mentor.created_at.desc())
        .all()
    )
    return [
        schemas.AdminMentorResponse(
            id=m.id,
            user_id=m.user_id,
            user_name=u.name,
            user_email=u.email,
            display_name=m.display_name,
            credential=m.credential,
            coaching_years=m.coaching_years,
            bio=m.bio,
            photo_url=m.photo_url,
            specialties=m.specialties or [],
            client_type=m.client_type,
            contact_url=m.contact_url,
            is_active=m.is_active,
            mentor_status=u.mentor_status,
            created_at=m.created_at,
        )
        for m, u in rows
    ]


@router.patch("/mentors/{user_id}/approve", response_model=schemas.SuccessResponse)
def approve_mentor(
    user_id: str,
    background_tasks: BackgroundTasks,
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="ユーザーが見つかりません")
    mentor = db.query(models.Mentor).filter(models.Mentor.user_id == user_id).first()
    if not mentor:
        raise HTTPException(status_code=404, detail="メンタープロフィールが見つかりません")

    user.role = "mentor"
    user.mentor_status = "approved"
    mentor.is_active = True
    db.commit()

    # バックグラウンドでメール送信（失敗しても承認自体には影響しない）
    email, display_name = user.email, mentor.display_name
    background_tasks.add_task(send_mentor_approved_email, email, display_name)

    return {"success": True}


@router.patch("/mentors/{user_id}/reject", response_model=schemas.SuccessResponse)
def reject_mentor(
    user_id: str,
    background_tasks: BackgroundTasks,
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="ユーザーが見つかりません")

    email, name = user.email, user.name
    user.mentor_status = "rejected"
    mentor = db.query(models.Mentor).filter(models.Mentor.user_id == user_id).first()
    display_name = mentor.display_name if mentor else name
    if mentor:
        db.delete(mentor)
    db.commit()

    background_tasks.add_task(send_mentor_rejected_email, email, display_name)

    return {"success": True}


@router.get("/purchases", response_model=List[schemas.AdminPurchaseResponse])
def list_purchases(
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(models.Credit, models.User.name, models.User.email)
        .join(models.User, models.Credit.user_id == models.User.id)
        .filter(models.Credit.reason == "purchase")
        .order_by(models.Credit.created_at.desc())
        .all()
    )
    return [
        schemas.AdminPurchaseResponse(
            id=c.id,
            user_name=name,
            user_email=email,
            credits=c.amount,
            amount_jpy=c.amount_jpy,
            created_at=c.created_at,
        )
        for c, name, email in rows
    ]


@router.patch("/mentors/{user_id}/toggle-active", response_model=schemas.SuccessResponse)
def toggle_mentor_active(
    user_id: str,
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    mentor = db.query(models.Mentor).filter(models.Mentor.user_id == user_id).first()
    if not mentor:
        raise HTTPException(status_code=404, detail="メンタープロフィールが見つかりません")
    mentor.is_active = not mentor.is_active
    db.commit()
    return {"success": True}


# ---- 既存の未分析者への再案内メール(E1・E2) ----

@router.post("/reactivation", response_model=schemas.ReactivationResponse)
def reactivation(
    body: schemas.ReactivationRequest,
    _admin: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """以前登録して未分析のままの人への再案内メール。

    dry_run=true(既定)では送らず、宛先の一覧(E1/E2の別、登録日、保有クレジット、
    お詫びのクレジットを付与するか)と、対象から外した人を返す。一覧を確認してから dry_run=false で送る。
    E2 の宛先で保有クレジットが0の人には、送信時にお詫びの1クレジットを付与する(1人1回)。
    送信済みの人は送信記録で除かれるので、途中で止まっても再実行できる。
    """
    if body.limit < 1 or body.limit > 500:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="limit は 1〜500 で指定してください")
    if not body.dry_run and not email_utils.reactivation_emails_enabled():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="再案内メールの送信は無効です(REACTIVATION_EMAILS_ENABLED が true ではありません)。宛先の確認は dry_run=true で行えます",
        )
    return reminder_service.run_reactivation(
        db, dry_run=body.dry_run, limit=body.limit, registered_before=body.registered_before,
    )
