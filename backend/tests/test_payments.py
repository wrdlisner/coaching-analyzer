"""クレジットパックの価格切り替えと、購入時の実支払額の記録の結合テスト。

ローカルの使い捨てPostgresを使う(conftest.py 参照)。Stripe への通信はしない
(決済セッションの作成は差し替え、Webhook はテスト用の署名鍵で署名した本文を送る)。
"""

import hashlib
import hmac
import importlib.util
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.db

WEBHOOK_SECRET = "whsec_test_secret"
PRICING_ENV = ("PACK_PRICING_EFFECTIVE_AT", "PASS_SALES_ENABLED", "PASS_PRICE_JPY", "PASS_DAYS",
               "PASS_ANALYSIS_LIMIT", "PASS_EXPIRY_EMAILS_ENABLED", "STRIPE_SECRET_KEY")


def utcnow():
    return datetime.now(timezone.utc)


@pytest.fixture(scope="module")
def client():
    """この変更の前のスキーマ(実支払額の列・パスの表と列が無い)から起動し、マイグレーションを通す"""
    from fastapi.testclient import TestClient
    import models  # noqa: F401 - テーブル定義を登録する
    from database import Base, engine

    assert engine.url.host in ("localhost", "127.0.0.1", "::1"), "本番DBにつながっています"

    Base.metadata.drop_all(bind=engine)
    with engine.connect() as conn:
        conn.execute(text("DROP TYPE IF EXISTS icf_level_enum, credit_reason_enum, job_status_enum CASCADE"))
        conn.commit()
    Base.metadata.create_all(bind=engine)
    with engine.connect() as conn:
        conn.execute(text("ALTER TABLE credits DROP COLUMN amount_jpy"))
        # 90日パスの列・テーブルも外して、起動時に作られることを確かめる
        for col in ("paid_with", "pass_id", "cost_units"):
            conn.execute(text(f"ALTER TABLE analysis_jobs DROP COLUMN {col}"))
        conn.execute(text("DROP TABLE passes"))
        conn.commit()

    import main

    with TestClient(main.app) as c:
        yield c


@pytest.fixture()
def db(client):
    from database import SessionLocal

    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """価格・パスの環境変数が、手元の設定や前のテストから混ざらないようにする"""
    for name in PRICING_ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def stripe_stub(monkeypatch):
    """決済セッションの作成を横取りする。作成時の引数を控えて、通信はしない"""
    import stripe
    from routers import payments

    created = []

    def fake_create(**kwargs):
        created.append(kwargs)
        return SimpleNamespace(id=f"cs_test_{uuid.uuid4().hex}", url="https://checkout.stripe.test/session")

    monkeypatch.setattr(stripe.checkout.Session, "create", fake_create)
    monkeypatch.setattr(payments, "STRIPE_SECRET_KEY", "sk_test_dummy")
    monkeypatch.setattr(payments, "STRIPE_WEBHOOK_SECRET", WEBHOOK_SECRET)
    return created


# ---------------------------------------------------------------------------
# 小道具
# ---------------------------------------------------------------------------

def register(client, credits=None):
    from database import SessionLocal
    import models

    email = f"buyer-{uuid.uuid4().hex[:10]}@example.test"
    res = client.post("/api/auth/register", json={
        "name": "購入花子", "email": email, "password": "password123", "icf_level": "none",
    })
    assert res.status_code == 200, res.text
    headers = {"Authorization": f"Bearer {res.json()['access_token']}"}
    me = client.get("/api/auth/me", headers=headers).json()
    if credits is not None:
        s = SessionLocal()
        s.query(models.User).filter(models.User.id == me["id"]).update({models.User.credits: credits})
        s.commit()
        s.close()
    return {"headers": headers, "id": me["id"], "email": email}


def me(client, user):
    return client.get("/api/auth/me", headers=user["headers"]).json()


def checkout(client, user, pack, coupon_code=None):
    return client.post("/api/payments/checkout", headers=user["headers"],
                       json={"pack": pack, "coupon_code": coupon_code})


def unit_amount(created_kwargs):
    return created_kwargs["line_items"][0]["price_data"]["unit_amount"]


def send_webhook(client, metadata, amount_total, event_id=None, session_id=None, payment_status="paid"):
    """checkout.session.completed を、テスト用の署名鍵で署名して送る"""
    payload = json.dumps({
        "id": event_id or f"evt_{uuid.uuid4().hex}",
        "object": "event",
        "type": "checkout.session.completed",
        "data": {"object": {
            "id": session_id or f"cs_test_{uuid.uuid4().hex}",
            "object": "checkout.session",
            "payment_status": payment_status,
            "amount_total": amount_total,
            "metadata": metadata,
        }},
    })
    timestamp = int(time.time())
    signature = hmac.new(
        WEBHOOK_SECRET.encode(), f"{timestamp}.{payload}".encode(), hashlib.sha256,
    ).hexdigest()
    return client.post(
        "/api/payments/webhook", content=payload,
        headers={"stripe-signature": f"t={timestamp},v1={signature}", "content-type": "application/json"},
    )


def purchase_rows(db, user_id):
    import models

    db.expire_all()
    return (
        db.query(models.Credit)
        .filter(models.Credit.user_id == user_id, models.Credit.reason == "purchase")
        .order_by(models.Credit.created_at)
        .all()
    )


def add_coupon(db, user_id, discount):
    import models

    code = f"FB-{uuid.uuid4().hex[:6].upper()}"
    db.add(models.Coupon(user_id=user_id, code=code, discount_amount=discount,
                         expires_at=utcnow() + timedelta(days=30)))
    db.commit()
    return code


def load_metrics_script():
    path = Path(__file__).resolve().parent.parent / "scripts" / "metrics_snapshot.py"
    spec = importlib.util.spec_from_file_location("metrics_snapshot", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def offer_prices(client):
    res = client.get("/api/payments/pack-offer")
    assert res.status_code == 200, res.text
    body = res.json()
    return body["revised"], {p["pack"]: (p["price_jpy"], p["save_jpy"]) for p in body["packs"]}


# ---------------------------------------------------------------------------
# A. パック価格の切り替え
# ---------------------------------------------------------------------------

def test_startup_adds_amount_column(client, db):
    cols = [r[0] for r in db.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'credits'"
    ))]
    assert "amount_jpy" in cols


def test_prices_stay_as_before_until_the_switch_is_set(client, stripe_stub):
    """PACK_PRICING_EFFECTIVE_AT を入れるまでは、デプロイしても改定前の価格のまま"""
    assert offer_prices(client) == (False, {"1": (500, 0), "3": (1200, 300), "10": (3500, 1500)})

    user = register(client)
    assert checkout(client, user, "3").status_code == 200
    assert checkout(client, user, "10").status_code == 200
    assert [unit_amount(k) for k in stripe_stub] == [1200, 3500]


def test_future_or_unreadable_switch_keeps_old_prices(client, stripe_stub, monkeypatch):
    user = register(client)
    future = (utcnow() + timedelta(hours=1)).isoformat()
    for value in (future, "12月3日", "   "):
        monkeypatch.setenv("PACK_PRICING_EFFECTIVE_AT", value)
        assert offer_prices(client)[0] is False
        assert checkout(client, user, "3").status_code == 200
    assert [unit_amount(k) for k in stripe_stub] == [1200, 1200, 1200]


def test_revised_prices_apply_after_the_switch(client, db, stripe_stub, monkeypatch):
    monkeypatch.setenv("PACK_PRICING_EFFECTIVE_AT", (utcnow() - timedelta(minutes=1)).isoformat())
    assert offer_prices(client) == (True, {"1": (500, 0), "3": (1400, 100), "10": (4500, 500)})

    user = register(client)
    for pack in ("1", "3", "10"):
        assert checkout(client, user, pack).status_code == 200
    assert [unit_amount(k) for k in stripe_stub] == [500, 1400, 4500]
    assert stripe_stub[1]["metadata"]["credits_to_add"] == "3"

    # クーポンは従来どおりパックに使える(¥300引き → ¥1,100)
    code = add_coupon(db, user["id"], 300)
    assert checkout(client, user, "3", coupon_code=code).status_code == 200
    assert unit_amount(stripe_stub[-1]) == 1100


def test_switch_time_without_timezone_is_read_as_japan_time(monkeypatch):
    import pricing

    monkeypatch.setenv("PACK_PRICING_EFFECTIVE_AT", "2026-12-03T12:00:00")
    before = datetime(2026, 12, 3, 2, 59, tzinfo=timezone.utc)   # 日本時間 11:59
    after = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)     # 日本時間 12:00
    assert pricing.pack_pricing_revised(before) is False
    assert pricing.pack_pricing_revised(after) is True
    assert pricing.pack_config(before)["3"]["price"] == 1200
    assert pricing.pack_config(after)["3"]["price"] == 1400

    monkeypatch.setenv("PACK_PRICING_EFFECTIVE_AT", "2026-12-03T03:00:00Z")
    assert pricing.pack_pricing_revised(before) is False
    assert pricing.pack_pricing_revised(after) is True


def test_webhook_records_the_amount_actually_paid(client, db, stripe_stub):
    user = register(client, credits=0)
    event_id = f"evt_{uuid.uuid4().hex}"
    metadata = {"user_id": user["id"], "pack": "3", "credits_to_add": "3", "coupon_id": ""}

    res = send_webhook(client, metadata, amount_total=1100, event_id=event_id)
    assert res.status_code == 200 and res.json() == {"status": "ok"}
    assert me(client, user)["credits"] == 3
    rows = purchase_rows(db, user["id"])
    assert [(r.amount, r.amount_jpy) for r in rows] == [(3, 1100)]

    # 同じイベントが再送されても、二重に付与しない
    res = send_webhook(client, metadata, amount_total=1100, event_id=event_id)
    assert res.json() == {"status": "already_processed"}
    assert me(client, user)["credits"] == 3
    assert len(purchase_rows(db, user["id"])) == 1

    # 未入金の完了イベントでは付与しない
    res = send_webhook(client, metadata, amount_total=1400, payment_status="unpaid")
    assert res.json() == {"status": "awaiting_payment"}
    assert me(client, user)["credits"] == 3


def test_webhook_rejects_a_bad_signature(client, stripe_stub):
    res = client.post("/api/payments/webhook", content="{}", headers={"stripe-signature": "t=1,v1=bad"})
    assert res.status_code == 400


def test_revenue_uses_paid_amount_and_legacy_price_only_when_missing(client, db, monkeypatch):
    """月売上: 実支払額があればそれを使い、無い購入(改定前)だけ改定前の定価で数える"""
    import models

    with db.get_bind().connect() as conn:
        conn.execute(text("DELETE FROM credits WHERE reason = 'purchase'"))
        conn.commit()
    user = register(client)
    for amount, amount_jpy in ((3, None), (10, None), (3, 1100), (10, 4500)):
        db.add(models.Credit(user_id=user["id"], amount=amount, reason="purchase", amount_jpy=amount_jpy))
    db.commit()

    metrics = load_metrics_script()
    with db.get_bind().connect() as conn:
        report = metrics.build(conn)
    this_month = utcnow().strftime("%Y-%m")
    line = next(l for l in report.splitlines() if l.startswith(f"| 売上 {this_month}"))
    # 1,200 + 3,500(改定前の定価) + 1,100 + 4,500(実支払額)
    assert "¥10,300" in line, line

    # 改定後の価格に切り替えても、実支払額の無い購入の金額は変わらない
    monkeypatch.setenv("PACK_PRICING_EFFECTIVE_AT", "2020-01-01")
    with db.get_bind().connect() as conn:
        assert "¥10,300" in next(
            l for l in metrics.build(conn).splitlines() if l.startswith(f"| 売上 {this_month}")
        )
