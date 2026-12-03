"""販売価格と90日パスの設定値。価格・上限は必ずここから読む(他の場所に直書きしない)。

切り替えは環境変数で行う(コードの変更・再デプロイは要らない):
  PACK_PRICING_EFFECTIVE_AT  クレジットパックの新価格を適用する日時。未設定の間は改定前の価格のまま。
                             例: 2026-12-03T12:00:00+09:00(タイムゾーンを省くと日本時間として扱う)
  PASS_SALES_ENABLED         90日パスを販売するか(既定 false)
  PASS_PRICE_JPY             パスの価格(既定 7800)
  PASS_DAYS                  パスの有効日数(既定 90)
  PASS_ANALYSIS_LIMIT        パスの利用上限(回数分。既定 40)
"""

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__)

JST = timezone(timedelta(hours=9))

# パックの種類(キーはAPIの pack、値は付与クレジット数)
PACK_CREDITS = {"1": 1, "3": 3, "10": 10}

# 改定前の価格。credits.amount_jpy が NULL の購入(=実支払額の記録を始める前)の売上推定にも使う
PACK_PRICES_BEFORE_REVISION = {"1": 500, "3": 1200, "10": 3500}
# 改定後の価格(PACK_PRICING_EFFECTIVE_AT 以降)
PACK_PRICES_REVISED = {"1": 500, "3": 1400, "10": 4500}

# 90日パス
PASS_PRODUCT = "icf_exam_90d"                 # passes.product
PASS_CHECKOUT_PRODUCT = "pass_icf_exam_90d"   # Stripe Checkout の metadata.product
PASS_NAME = "ICF試験対策 90日パス"
# 発売時の先行価格。PASS_PRICE_JPY がこの値の間だけ「先行価格」の表記を出す
PASS_INTRO_PRICE_JPY = 7800


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.error(f"{name} が数値ではありません({raw!r})。既定値 {default} を使います")
        return default
    if value < minimum:
        logger.error(f"{name} が小さすぎます({value})。既定値 {default} を使います")
        return default
    return value


# ---------------------------------------------------------------------------
# クレジットパック
# ---------------------------------------------------------------------------

def pack_pricing_effective_at() -> Optional[datetime]:
    """新価格を適用する日時(UTC)。未設定・読めない値のときは None(=改定前のまま)"""
    raw = (os.getenv("PACK_PRICING_EFFECTIVE_AT") or "").strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        logger.error(f"PACK_PRICING_EFFECTIVE_AT を日時として読めません({raw!r})。改定前の価格のままにします")
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=JST)
    return value.astimezone(timezone.utc)


def pack_pricing_revised(now: Optional[datetime] = None) -> bool:
    """クレジットパックの新価格が適用されているか"""
    effective_at = pack_pricing_effective_at()
    if effective_at is None:
        return False
    return (now or datetime.now(timezone.utc)) >= effective_at


def pack_config(now: Optional[datetime] = None) -> dict:
    """いま販売しているパック。{"3": {"price": 1400, "credits": 3}, ...}"""
    prices = PACK_PRICES_REVISED if pack_pricing_revised(now) else PACK_PRICES_BEFORE_REVISION
    return {pack: {"price": prices[pack], "credits": credits} for pack, credits in PACK_CREDITS.items()}


def legacy_pack_price(credits: int) -> Optional[int]:
    """実支払額の記録が無い購入(credits.amount_jpy が NULL)の定価。該当パックが無ければ None"""
    return PACK_PRICES_BEFORE_REVISION.get(str(credits))


# ---------------------------------------------------------------------------
# 90日パス
# ---------------------------------------------------------------------------

def pass_sales_enabled() -> bool:
    return _env_flag("PASS_SALES_ENABLED", False)


def pass_price_jpy() -> int:
    return _env_int("PASS_PRICE_JPY", PASS_INTRO_PRICE_JPY)


def pass_days() -> int:
    return _env_int("PASS_DAYS", 90)


def pass_analysis_limit() -> int:
    return _env_int("PASS_ANALYSIS_LIMIT", 40)


def pass_is_intro_price() -> bool:
    return pass_price_jpy() == PASS_INTRO_PRICE_JPY
