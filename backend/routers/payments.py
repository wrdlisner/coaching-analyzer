"""Payments router: Stripe Checkout and Webhook"""

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import job_service
import models
import pass_service
import pricing
import auth as auth_utils
from database import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/payments", tags=["payments"])

STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET")
_raw_frontend_url = os.environ.get("FRONTEND_URL", "https://frontend-production-9f67.up.railway.app")
FRONTEND_URL = _raw_frontend_url.split(",")[0].strip().rstrip("/")

# パックの価格は pricing.pack_config() から読む(改定前後の切り替えは環境変数。pricing.py 参照)


class CheckoutRequest(BaseModel):
    pack: str
    coupon_code: Optional[str] = None


@router.get("/pack-offer")
def get_pack_offer():
    """いま販売しているクレジットパック(画面の金額表示はここから取る。ログイン不要)"""
    config = pricing.pack_config()
    single = config["1"]["price"]
    return {
        # 改定後の価格が適用されているか(特商法ページ・更新履歴の出し分けに使う)
        "revised": pricing.pack_pricing_revised(),
        "packs": [
            {
                "pack": pack,
                "credits": item["credits"],
                "price_jpy": item["price"],
                # 1回分を同じ回数だけ買った場合との差額
                "save_jpy": max(0, single * item["credits"] - item["price"]),
            }
            for pack, item in config.items()
        ],
    }


@router.get("/pass-offer")
def get_pass_offer():
    """90日パスの販売条件(画面の金額・条件の表示はここから取る。ログイン不要)。

    販売していない間(PASS_SALES_ENABLED=false)は、金額や条件を返さない。
    """
    if not pricing.pass_sales_enabled():
        return {
            "enabled": False, "name": None, "price_jpy": None, "days": None, "analysis_limit": None,
            "standard_units": None, "deep_units": None, "intro_price": False,
        }
    return {
        "enabled": True,
        "name": pricing.PASS_NAME,
        "price_jpy": pricing.pass_price_jpy(),
        "days": pricing.pass_days(),
        "analysis_limit": pricing.pass_analysis_limit(),
        # 分析1回で消費する回数分
        "standard_units": job_service.TIER_CREDITS["standard"],
        "deep_units": job_service.TIER_CREDITS["deep"],
        # 先行価格で販売中か(「先行価格」の表記を出すかどうか)
        "intro_price": pricing.pass_is_intro_price(),
    }


@router.post("/checkout-pass")
def create_pass_checkout(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    """90日パスの決済セッションを作る。クーポンは受け付けない"""
    if not pricing.pass_sales_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")

    # 期限切れ、または上限を使い切ったあとは再購入できる
    if pass_service.get_active_pass(db, current_user.id) is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="利用中のパスがあります",
        )

    if not STRIPE_SECRET_KEY:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stripe設定が不完全です",
        )

    price = pricing.pass_price_jpy()
    days = pricing.pass_days()
    analysis_limit = pricing.pass_analysis_limit()
    stripe.api_key = STRIPE_SECRET_KEY

    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            allowed_payment_method_types=["card"],
            line_items=[
                {
                    "price_data": {
                        "currency": "jpy",
                        "unit_amount": price,
                        "product_data": {"name": pricing.PASS_NAME},
                    },
                    "quantity": 1,
                }
            ],
            success_url=f"{FRONTEND_URL}/dashboard?payment=pass_success",
            cancel_url=f"{FRONTEND_URL}/dashboard?payment=cancel",
            expires_at=int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp()),
            metadata={
                "user_id": str(current_user.id),
                "product": pricing.PASS_CHECKOUT_PRODUCT,
                # 購入画面に表示した条件を控えておく(決済の完了までに設定値が変わっても、表示した条件で作る)
                "pass_days": str(days),
                "pass_analysis_limit": str(analysis_limit),
            },
        )
    except stripe.error.StripeError as e:
        logger.error(f"Stripe Checkout Session作成エラー(パス): {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="決済セッションの作成に失敗しました",
        )

    return {"url": session.url}


def _positive_int(value, default: int) -> int:
    try:
        number = int(value)
    except (ValueError, TypeError):
        return default
    return number if number > 0 else default


def _create_pass_from_checkout(db: Session, session_obj: dict, metadata: dict, event_id) -> dict:
    """決済が完了したパスを1行作る(Webhook)。user.credits と credits 台帳には触れない"""
    user_id = metadata.get("user_id")
    checkout_session_id = session_obj.get("id")
    if not user_id or not checkout_session_id:
        logger.error(f"Webhookメタデータ不足(パス): {metadata}")
        return {"status": "ignored"}

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        logger.error(f"ユーザーが見つかりません(パス): {user_id}")
        return {"status": "ignored"}

    already = db.query(models.Pass).filter(
        models.Pass.checkout_session_id == checkout_session_id
    ).first()
    if already:
        logger.info(f"作成済みのパスをスキップ: session={checkout_session_id}")
        return {"status": "already_processed"}

    now = datetime.now(timezone.utc)
    if pass_service.get_active_pass(db, user.id, now) is not None:
        # 別タブでの二重購入など。行は作る(返金は手動対応)
        logger.warning(
            f"有効なパスがある状態でパスの購入が完了しました: user_id={user_id}, session={checkout_session_id}"
        )

    days = _positive_int(metadata.get("pass_days"), pricing.pass_days())
    analysis_limit = _positive_int(metadata.get("pass_analysis_limit"), pricing.pass_analysis_limit())
    amount_total = session_obj.get("amount_total")
    db.add(models.Pass(
        user_id=user.id,
        product=pricing.PASS_PRODUCT,
        starts_at=now,
        ends_at=now + timedelta(days=days),
        analysis_limit=analysis_limit,
        analysis_used=0,
        price_paid_jpy=amount_total if isinstance(amount_total, int) else None,
        checkout_session_id=checkout_session_id,
    ))
    try:
        db.commit()
    except IntegrityError:
        # 同一イベントの並行処理(stripe_events 主キー衝突)、または同じ決済のパスが作成済み(一意制約)
        db.rollback()
        logger.info(f"並行処理されたWebhookイベントをスキップ(パス): {event_id}")
        return {"status": "already_processed"}
    logger.info(f"パス作成完了: user_id={user_id}, days={days}, limit={analysis_limit}")
    return {"status": "ok"}


@router.post("/checkout")
def create_checkout(
    body: CheckoutRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_utils.get_current_user),
):
    pack_config = pricing.pack_config()
    if body.pack not in pack_config:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="pack は '1', '3', '10' のいずれかを指定してください",
        )

    if not STRIPE_SECRET_KEY:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stripe設定が不完全です",
        )

    config = pack_config[body.pack]
    discount = 0
    coupon_obj = None

    if body.coupon_code:
        now = datetime.now(timezone.utc)
        coupon_obj = db.query(models.Coupon).filter(
            models.Coupon.code == body.coupon_code,
            models.Coupon.user_id == current_user.id,
            models.Coupon.used_at == None,
            models.Coupon.expires_at > now,
        ).first()
        if not coupon_obj:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="クーポンが無効または期限切れです",
            )

        # 同じクーポンで複数の決済セッションを並行作成できないよう、原子的に1時間予約する
        # （決済が完了しなかった場合は1時間後に自動的に再利用可能になる）
        claimed = (
            db.query(models.Coupon)
            .filter(
                models.Coupon.id == coupon_obj.id,
                models.Coupon.used_at == None,
                or_(
                    models.Coupon.reserved_until == None,
                    models.Coupon.reserved_until <= now,
                ),
            )
            .update({models.Coupon.reserved_until: now + timedelta(hours=1)}, synchronize_session=False)
        )
        if not claimed:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="このクーポンは別の決済処理で使用中です。決済を完了していない場合は1時間後に再度お試しください。",
            )
        db.commit()
        discount = coupon_obj.discount_amount

    final_price = max(0, config["price"] - discount)
    stripe.api_key = STRIPE_SECRET_KEY

    try:
        # payment_method_types は新しいStripe APIバージョンで廃止された。
        # 後継の allowed_payment_method_types で、ダッシュボードで有効な決済手段のうち
        # カードだけに絞り込む（銀行振込など入金が後から確定する手段を出さないため）。
        session = stripe.checkout.Session.create(
            mode="payment",
            allowed_payment_method_types=["card"],
            line_items=[
                {
                    "price_data": {
                        "currency": "jpy",
                        "unit_amount": final_price,
                        "product_data": {
                            "name": f"クレジット {config['credits']}回分"
                            + (f"（¥{discount}クーポン適用）" if discount else ""),
                        },
                    },
                    "quantity": 1,
                }
            ],
            success_url=f"{FRONTEND_URL}/dashboard?payment=success",
            cancel_url=f"{FRONTEND_URL}/dashboard?payment=cancel",
            # クーポン予約期間（1時間）と合わせてセッションを失効させる
            expires_at=int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp()),
            metadata={
                "user_id": str(current_user.id),
                "pack": body.pack,
                "credits_to_add": str(config["credits"]),
                "coupon_id": str(coupon_obj.id) if coupon_obj else "",
            },
        )
    except stripe.error.StripeError as e:
        logger.error(f"Stripe Checkout Session作成エラー: {e}")
        if coupon_obj:
            # セッション作成に失敗した場合はクーポン予約を解放する
            db.query(models.Coupon).filter(models.Coupon.id == coupon_obj.id).update(
                {models.Coupon.reserved_until: None}, synchronize_session=False
            )
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="決済セッションの作成に失敗しました",
        )

    return {"url": session.url}


@router.post("/webhook")
async def stripe_webhook(request: Request, db: Session = Depends(get_db)):
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")

    if not STRIPE_WEBHOOK_SECRET:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Webhook設定が不完全です",
        )

    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, STRIPE_WEBHOOK_SECRET
        )
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid payload")
    except stripe.error.SignatureVerificationError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid signature")

    # stripe-python v5以降はStripeObjectが.get()非対応のため、rawペイロードをdictで扱う
    event_dict = json.loads(payload)

    if event_dict.get("type") == "checkout.session.completed":
        # 冪等性チェック：Stripeは同一イベントを再送することがあるため、
        # 処理済みイベントIDを記録して二重クレジット付与を防ぐ
        event_id = event_dict.get("id")
        if event_id:
            already_processed = db.query(models.StripeEvent).filter(
                models.StripeEvent.id == event_id
            ).first()
            if already_processed:
                logger.info(f"処理済みWebhookイベントをスキップ: {event_id}")
                return {"status": "already_processed"}
            db.add(models.StripeEvent(id=event_id))

        session_obj = event_dict["data"]["object"]

        # コンビニ払いなどの後払い手段では、入金前に completed が届く（payment_status="unpaid"）。
        # 未入金のままクレジットを付与しないよう、ここで処理を止める。
        if session_obj.get("payment_status") == "unpaid":
            logger.warning(f"未入金のCheckout完了イベントをスキップ: session={session_obj.get('id')}")
            return {"status": "awaiting_payment"}

        metadata = session_obj.get("metadata") or {}

        # 90日パスの購入。クレジットの判定(credits_to_add が無ければ ignored)より前で分ける
        if metadata.get("product") == pricing.PASS_CHECKOUT_PRODUCT:
            return _create_pass_from_checkout(db, session_obj, metadata, event_id)

        user_id = metadata.get("user_id")
        credits_to_add = metadata.get("credits_to_add")

        if not user_id or not credits_to_add:
            logger.error(f"Webhookメタデータ不足: {metadata}")
            return {"status": "ignored"}

        try:
            credits_int = int(credits_to_add)
        except (ValueError, TypeError):
            logger.error(f"credits_to_add が不正な値です: {credits_to_add}")
            return {"status": "ignored"}

        user = db.query(models.User).filter(
            models.User.id == user_id
        ).first()

        if not user:
            logger.error(f"ユーザーが見つかりません: {user_id}")
            return {"status": "ignored"}

        user.credits += credits_int
        # 実支払額(クーポン適用後)。売上の集計はこの値を使う(価格を変えても過去分が狂わないように)
        amount_total = session_obj.get("amount_total")
        credit_record = models.Credit(
            user_id=user.id,
            amount=credits_int,
            reason="purchase",
            amount_jpy=amount_total if isinstance(amount_total, int) else None,
        )
        db.add(credit_record)

        coupon_id = metadata.get("coupon_id")
        if coupon_id:
            coupon = db.query(models.Coupon).filter(models.Coupon.id == coupon_id).first()
            if coupon and coupon.used_at is None:
                coupon.used_at = datetime.now(timezone.utc)

        try:
            db.commit()
        except IntegrityError:
            # 同一イベントが並行処理された場合（stripe_events主キー衝突）
            db.rollback()
            logger.info(f"並行処理されたWebhookイベントをスキップ: {event_id}")
            return {"status": "already_processed"}
        logger.info(f"クレジット追加完了: user_id={user_id}, credits={credits_int}")

    return {"status": "ok"}
