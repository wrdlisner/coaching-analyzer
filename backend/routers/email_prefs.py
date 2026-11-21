"""ご案内メールの配信停止(ログイン不要)

メールの末尾のリンク({FRONTEND_URL}/unsubscribe?u=…&sig=…)から呼ばれる。
u はユーザーID、sig は用途専用の鍵でのHMAC-SHA256(reminder_service.py)。
ログイン用のJWTとは形式も検証経路も別で、この文字列でログインはできない。

止めるのは「ご案内メール」だけ。分析の完了・失敗メールやパスワード再設定には影響しない。
"""

import logging
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

import models
import reminder_service
import schemas
from database import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/email", tags=["email"])

_INVALID_LINK = "配信停止のリンクが正しくありません。メールのリンクをもう一度開いてください。"


@router.post("/unsubscribe", response_model=schemas.SuccessResponse)
async def unsubscribe(request: Request, db: Session = Depends(get_db)):
    """ご案内メールの配信を停止する。何度呼んでも結果は同じ。

    u と sig は、クエリ文字列(メールソフトの「配信停止」ボタン = List-Unsubscribe-Post)
    またはJSONの本文(配信停止ページ)のどちらでも受け取る。
    """
    user_id = request.query_params.get("u")
    signature = request.query_params.get("sig")
    if not user_id or not signature:
        try:
            body = await request.json()
        except Exception:
            body = None
        if isinstance(body, dict):
            user_id = body.get("u")
            signature = body.get("sig")

    if not reminder_service.verify_unsubscribe(str(user_id or ""), str(signature or "")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_INVALID_LINK)

    user = db.query(models.User).filter(models.User.id == UUID(str(user_id))).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_INVALID_LINK)

    if user.email_optout_at is None:
        user.email_optout_at = datetime.now(timezone.utc)
        db.commit()
        logger.info(f"ご案内メールの配信停止: user={user.id}")
    return {"success": True}
