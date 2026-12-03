"""ICF試験対策 90日パスの結合テスト: 販売フラグ・購入・Webhook・分析での消費・失敗時の戻し・期限前メール・計測。

ローカルの使い捨てPostgresを使う(conftest.py 参照)。Stripe・音声変換・文字起こし・AI分析・
メール送信はすべて差し替えるので、外部への通信はしない。
"""

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

# 小道具と差し替えは、既存のテストのものをそのまま使う
from test_job_flow import (  # noqa: F401
    active, credit_rows, insert_job, job_status, outbox, pipeline, upload,
)
from test_payments import (  # noqa: F401
    clean_env, client, db, load_metrics_script, me, register, send_webhook, stripe_stub, unit_amount,
)

pytestmark = pytest.mark.db

PASS_METADATA = "pass_icf_exam_90d"


def utcnow():
    return datetime.now(timezone.utc)


@pytest.fixture()
def sales_on(monkeypatch):
    monkeypatch.setenv("PASS_SALES_ENABLED", "true")


def checkout_pass(client, user):
    return client.post("/api/payments/checkout-pass", headers=user["headers"])


def pass_webhook(client, user, event_id=None, session_id=None, amount_total=7800, **extra_metadata):
    metadata = {"user_id": user["id"], "product": PASS_METADATA, **extra_metadata}
    return send_webhook(client, metadata, amount_total, event_id=event_id, session_id=session_id)


def give_pass(db, user, limit=40, used=0, ends_in_days=90, started_days_ago=0):
    """パスを1つ直接作る(購入済みの状態を用意する)"""
    import models

    now = utcnow()
    p = models.Pass(
        user_id=user["id"], product="icf_exam_90d",
        starts_at=now - timedelta(days=started_days_ago),
        ends_at=now + timedelta(days=ends_in_days),
        analysis_limit=limit, analysis_used=used, price_paid_jpy=7800,
        checkout_session_id=f"cs_test_{uuid.uuid4().hex}",
    )
    db.add(p)
    db.commit()
    return p.id


def passes_of(db, user):
    import models

    db.expire_all()
    return (
        db.query(models.Pass).filter(models.Pass.user_id == user["id"])
        .order_by(models.Pass.created_at).all()
    )


def used(db, pass_id):
    import models

    db.expire_all()
    return db.query(models.Pass).filter(models.Pass.id == pass_id).first().analysis_used


def get_job(db, job_id):
    import models

    db.expire_all()
    return db.query(models.AnalysisJob).filter(models.AnalysisJob.id == job_id).first()


# ---------------------------------------------------------------------------
# 起動時: テーブルと列
# ---------------------------------------------------------------------------

def test_startup_creates_pass_table_and_job_columns(client, db):
    def columns(table):
        return {r[0] for r in db.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = :t"
        ), {"t": table})}

    assert {"paid_with", "pass_id", "cost_units"} <= columns("analysis_jobs")
    assert {
        "id", "user_id", "product", "starts_at", "ends_at", "analysis_limit", "analysis_used",
        "price_paid_jpy", "checkout_session_id", "expiry_notified_at", "created_at",
    } <= columns("passes")


# ---------------------------------------------------------------------------
# 販売フラグ
# ---------------------------------------------------------------------------

def test_sales_flag_off_hides_the_offer_and_checkout_is_404(client, stripe_stub):
    """PASS_SALES_ENABLED を入れるまでは、条件も金額も返さず、購入APIは 404"""
    offer = client.get("/api/payments/pass-offer").json()
    assert offer["enabled"] is False
    assert all(offer[k] is None for k in ("name", "price_jpy", "days", "analysis_limit"))
    assert "7800" not in json.dumps(offer)

    user = register(client)
    assert checkout_pass(client, user).status_code == 404
    assert stripe_stub == []
    assert me(client, user)["active_pass"] is None


def test_offer_follows_the_settings(client, sales_on, monkeypatch):
    assert client.get("/api/payments/pass-offer").json() == {
        "enabled": True, "name": "ICF試験対策 90日パス", "price_jpy": 7800, "days": 90,
        "analysis_limit": 40, "standard_units": 1, "deep_units": 2, "intro_price": True,
    }
    monkeypatch.setenv("PASS_PRICE_JPY", "8800")
    monkeypatch.setenv("PASS_DAYS", "60")
    monkeypatch.setenv("PASS_ANALYSIS_LIMIT", "30")
    offer = client.get("/api/payments/pass-offer").json()
    assert (offer["price_jpy"], offer["days"], offer["analysis_limit"], offer["intro_price"]) == (8800, 60, 30, False)


# ---------------------------------------------------------------------------
# 購入と Webhook
# ---------------------------------------------------------------------------

def test_checkout_creates_a_card_payment_without_coupon(client, db, sales_on, stripe_stub):
    user = register(client)
    res = checkout_pass(client, user)
    assert res.status_code == 200 and res.json()["url"].startswith("https://")

    kwargs = stripe_stub[-1]
    assert kwargs["mode"] == "payment"
    assert unit_amount(kwargs) == 7800
    assert kwargs["line_items"][0]["price_data"]["product_data"]["name"] == "ICF試験対策 90日パス"
    assert kwargs["success_url"] == "https://app.test/dashboard?payment=pass_success"
    assert kwargs["metadata"]["user_id"] == user["id"]
    assert kwargs["metadata"]["product"] == PASS_METADATA
    assert "coupon_id" not in kwargs["metadata"] and "credits_to_add" not in kwargs["metadata"]


def test_webhook_creates_one_pass_and_resend_does_not_duplicate(client, db, sales_on, stripe_stub):
    user = register(client, credits=1)
    event_id = f"evt_{uuid.uuid4().hex}"
    session_id = f"cs_test_{uuid.uuid4().hex}"

    res = pass_webhook(client, user, event_id=event_id, session_id=session_id)
    assert res.status_code == 200 and res.json() == {"status": "ok"}

    rows = passes_of(db, user)
    assert len(rows) == 1
    p = rows[0]
    assert (p.product, p.analysis_limit, p.analysis_used, p.price_paid_jpy) == ("icf_exam_90d", 40, 0, 7800)
    assert p.checkout_session_id == session_id
    assert p.ends_at - p.starts_at == timedelta(days=90)
    assert abs((p.starts_at.replace(tzinfo=timezone.utc) - utcnow()).total_seconds()) < 60

    # クレジットは変わらず、台帳にも行を作らない
    info = me(client, user)
    assert info["credits"] == 1
    assert credit_rows(db, user["id"], "purchase") == []
    assert info["active_pass"]["product"] == "icf_exam_90d"
    assert (info["active_pass"]["days_left"], info["active_pass"]["analysis_limit"]) == (90, 40)
    assert (info["active_pass"]["analysis_used"], info["active_pass"]["analysis_remaining"]) == (0, 40)

    # 同じイベントの再送 → 2行にならない
    assert pass_webhook(client, user, event_id=event_id, session_id=session_id).json() == {"status": "already_processed"}
    # 別のイベントIDで同じ決済が届いても → 2行にならない
    assert pass_webhook(client, user, session_id=session_id).json() == {"status": "already_processed"}
    assert len(passes_of(db, user)) == 1

    # 有効なパスがある間は、購入APIが 400
    res = checkout_pass(client, user)
    assert res.status_code == 400 and res.json()["detail"] == "利用中のパスがあります"


def test_webhook_keeps_the_terms_shown_at_checkout(client, db, sales_on, stripe_stub, monkeypatch):
    """決済の完了までに設定値が変わっても、購入画面に出した条件(メタデータ)でパスを作る"""
    user = register(client)
    monkeypatch.setenv("PASS_ANALYSIS_LIMIT", "10")
    monkeypatch.setenv("PASS_DAYS", "30")
    pass_webhook(client, user, pass_days="90", pass_analysis_limit="40")
    p = passes_of(db, user)[0]
    assert p.analysis_limit == 40 and p.ends_at - p.starts_at == timedelta(days=90)

    # メタデータに無ければ、その時点の設定値を写す
    other = register(client)
    pass_webhook(client, other)
    q = passes_of(db, other)[0]
    assert q.analysis_limit == 10 and q.ends_at - q.starts_at == timedelta(days=30)


def test_unpaid_or_unknown_user_does_not_create_a_pass(client, db, sales_on, stripe_stub):
    user = register(client)
    res = send_webhook(client, {"user_id": user["id"], "product": PASS_METADATA}, 7800, payment_status="unpaid")
    assert res.json() == {"status": "awaiting_payment"}
    res = send_webhook(client, {"user_id": str(uuid.uuid4()), "product": PASS_METADATA}, 7800)
    assert res.json() == {"status": "ignored"}
    assert passes_of(db, user) == []


def test_second_purchase_while_active_still_creates_a_row(client, db, sales_on, stripe_stub, pipeline):
    """別タブでの二重購入など。行は作り(返金は手動)、終了が早いパスから使う"""
    user = register(client, credits=0)
    first = give_pass(db, user, ends_in_days=10)
    assert pass_webhook(client, user).json() == {"status": "ok"}
    assert len(passes_of(db, user)) == 2

    assert upload(client, user).status_code == 202
    assert used(db, first) == 1
    assert me(client, user)["active_pass"]["days_left"] == 10


# ---------------------------------------------------------------------------
# 分析での消費
# ---------------------------------------------------------------------------

def test_pass_pays_one_for_standard_and_two_for_deep(client, db, pipeline):
    user = register(client, credits=3)
    pass_id = give_pass(db, user)

    res = upload(client, user, tier="standard")
    assert res.status_code == 202
    assert used(db, pass_id) == 1
    job = get_job(db, res.json()["job_id"])
    assert (job.paid_with, str(job.pass_id), job.cost_units, job.status) == ("pass", str(pass_id), 1, "completed")

    res = upload(client, user, tier="deep")
    assert res.status_code == 202
    assert used(db, pass_id) == 3
    job = get_job(db, res.json()["job_id"])
    assert (job.paid_with, job.cost_units) == ("pass", 2)

    # クレジットは変わらず、台帳にも消費の行を作らない
    info = me(client, user)
    assert info["credits"] == 3
    assert credit_rows(db, user["id"], "analysis") == []
    assert (info["active_pass"]["analysis_used"], info["active_pass"]["analysis_remaining"]) == (3, 37)


def test_deep_with_one_left_is_paid_by_credits_or_402(client, db, pipeline):
    user = register(client, credits=2)
    pass_id = give_pass(db, user, limit=40, used=39)

    # 残り1回分でディープ分析 → クレジットで払う(パスは減らない)
    res = upload(client, user, tier="deep")
    assert res.status_code == 202
    assert used(db, pass_id) == 39
    assert me(client, user)["credits"] == 0
    assert credit_rows(db, user["id"], "analysis") == [-2]
    job = get_job(db, res.json()["job_id"])
    assert (job.paid_with, job.pass_id, job.cost_units) == ("credit", None, 2)

    # クレジットも無ければ 402
    res = upload(client, user, tier="deep")
    assert res.status_code == 402
    assert "パスの残り回数とクレジットが不足しています" in res.json()["detail"]
    assert used(db, pass_id) == 39

    # 通常分析なら、残りの1回分で払える
    assert upload(client, user, tier="standard").status_code == 202
    assert used(db, pass_id) == 40
    assert me(client, user)["active_pass"] is None  # 上限に達したパスは「有効」ではない


def test_after_limit_or_expiry_analysis_goes_back_to_credits(client, db, pipeline, sales_on, stripe_stub):
    # 上限到達後
    user = register(client, credits=1)
    full = give_pass(db, user, limit=40, used=40)
    assert me(client, user)["active_pass"] is None
    assert upload(client, user).status_code == 202
    assert used(db, full) == 40 and me(client, user)["credits"] == 0
    res = upload(client, user)
    assert res.status_code == 402 and res.json()["detail"].startswith("クレジットが不足しています")
    # 使い切ったあとは再購入できる
    assert checkout_pass(client, user).status_code == 200

    # 期限切れ後
    other = register(client, credits=1)
    expired = give_pass(db, other, used=5, ends_in_days=-1, started_days_ago=91)
    assert me(client, other)["active_pass"] is None
    assert upload(client, other).status_code == 202
    assert used(db, expired) == 5 and me(client, other)["credits"] == 0
    assert credit_rows(db, other["id"], "analysis") == [-1]
    assert checkout_pass(client, other).status_code == 200


def test_concurrent_uploads_cannot_exceed_the_limit(client, db):
    """残りの確認と加算が1つの UPDATE になっていること(同時に払おうとしても上限を超えない)"""
    import pass_service
    from database import SessionLocal

    user = register(client, credits=0)
    pass_id = give_pass(db, user, limit=40, used=37)   # 残り3回分

    results = []
    barrier = threading.Barrier(8)

    def worker():
        session = SessionLocal()
        try:
            barrier.wait(timeout=10)
            paid = pass_service.consume(session, user["id"], 1)
            session.commit()
            results.append(paid)
        finally:
            session.close()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert len(results) == 8
    assert len([r for r in results if r is not None]) == 3
    assert used(db, pass_id) == 40

    # ディープ分析(2回分)を2件同時に、残り3回分に対して → 1件だけ払える
    other = register(client, credits=0)
    other_pass = give_pass(db, other, limit=40, used=37)
    results.clear()
    barrier2 = threading.Barrier(2)

    def deep_worker():
        session = SessionLocal()
        try:
            barrier2.wait(timeout=10)
            paid = pass_service.consume(session, other["id"], 2)
            session.commit()
            results.append(paid)
        finally:
            session.close()

    threads = [threading.Thread(target=deep_worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len([r for r in results if r is not None]) == 1
    assert used(db, other_pass) == 39


def test_two_simultaneous_upload_requests_respect_the_limit(client, db, pipeline):
    """受付API を2件同時に呼んでも、残り1回分のパスで払えるのは1件だけ(もう1件は 402)"""
    user = register(client, credits=0)
    pass_id = give_pass(db, user, limit=40, used=39)

    codes = []
    barrier = threading.Barrier(2)

    def worker():
        barrier.wait(timeout=10)
        codes.append(upload(client, user).status_code)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert sorted(codes) == [202, 402]
    assert used(db, pass_id) == 40


# ---------------------------------------------------------------------------
# 失敗時の戻し(3か所)と文言
# ---------------------------------------------------------------------------

def test_failed_analysis_restores_the_pass_and_says_so(client, db, outbox, pipeline):
    def broken(utterances, **kwargs):
        raise json.JSONDecodeError("Expecting ',' delimiter", '{"a": 1 "b": 2}', 8)

    pipeline["analyze"] = broken
    user = register(client, credits=5)
    pass_id = give_pass(db, user, used=10)

    res = upload(client, user, tier="deep", name="deep.m4a")
    job_id = res.json()["job_id"]

    # パスの回数が戻り、クレジットには触れない(返金の行も作らない)
    assert used(db, pass_id) == 10
    assert me(client, user)["credits"] == 5
    assert credit_rows(db, user["id"], "refund") == []
    job = get_job(db, job_id)
    assert (job.status, job.paid_with, job.refunded_credits) == ("failed", "pass", 2)

    # 画面(分析ページ)の文言
    expected = "AIの分析結果を正しく受け取れませんでした。パスの利用回数は消費されていません。時間をおいてもう一度お試しください。"
    assert job_status(client, user, job_id)["error_message"] == expected
    # ダッシュボードの分析状況カード
    shown = active(client, user)["job"]
    assert shown["error_message"] == expected and shown["refunded"] is True
    assert "クレジットは返却済み" not in shown["error_message"]

    # 失敗メール(T2)
    mails = [m for m in outbox if m["to"] == user["email"]]
    assert len(mails) == 1
    assert mails[0]["subject"] == "【Coachmark】分析を完了できませんでした(パスの利用回数は消費されていません)"
    assert "パスの利用回数は消費されていません。" in mails[0]["text"]
    assert "パスの利用回数は消費されていません。" in mails[0]["html"]
    assert "クレジットは返却済み" not in mails[0]["text"] and "クレジットは返却済み" not in mails[0]["html"]

    # 運営通知
    ops = [m for m in outbox if m["to"] == "ops@example.test"]
    assert "支払い: 90日パス" in ops[0]["text"] and "パスに戻した回数: 2" in ops[0]["text"]


def test_jobs_interrupted_by_restart_or_sweep_restore_the_pass(client, db, outbox):
    import job_service

    user = register(client, credits=0)
    pass_id = give_pass(db, user, used=5)   # うち3回分が、下の処理中ジョブの分
    old_deep = insert_job(db, user["id"], tier="deep", minutes_ago=40, stage="transcribing",
                          paid_with="pass", pass_id=pass_id, cost_units=2)
    fresh = insert_job(db, user["id"], tier="standard", minutes_ago=5,
                       paid_with="pass", pass_id=pass_id, cost_units=1)

    # 10分おきの打ち切り: 古いジョブだけ
    assert job_service.fail_interrupted_jobs(older_than_minutes=30) == 1
    assert used(db, pass_id) == 3
    assert get_job(db, old_deep).refunded_credits == 2
    assert job_status(client, user, old_deep)["error_message"] == (
        "サーバーの都合で分析が中断されました。パスの利用回数は消費されていません。お手数ですが、もう一度アップロードしてください。"
    )
    # 2回続けて走っても、二重には戻さない
    assert job_service.fail_interrupted_jobs(older_than_minutes=30) == 0
    assert used(db, pass_id) == 3

    # 起動時(サーバー再起動で中断): 残りのジョブもすべて
    assert job_service.fail_interrupted_jobs() == 1
    assert used(db, pass_id) == 2
    assert get_job(db, fresh).status == "failed"

    # クレジットには一切触れていない
    assert me(client, user)["credits"] == 0
    assert credit_rows(db, user["id"], "refund") == []
    assert len([m for m in outbox if m["to"] == user["email"]]) == 2


def test_credit_jobs_still_refund_credits_including_jobs_without_cost_units(client, db, outbox):
    """クレジット払いは従来どおり返金。cost_units が無い古いジョブは analysis_tier から決める"""
    import job_service

    user = register(client, credits=0)
    give_pass(db, user, used=0)  # パスを持っていても、クレジットで払ったジョブはクレジットで返す
    insert_job(db, user["id"], tier="deep", minutes_ago=40)                       # 列の導入前(NULL)
    insert_job(db, user["id"], tier="standard", minutes_ago=40, paid_with="credit", cost_units=1)

    assert job_service.fail_interrupted_jobs(older_than_minutes=30) == 2
    assert me(client, user)["credits"] == 3
    assert sorted(credit_rows(db, user["id"], "refund")) == [1, 2]
    assert me(client, user)["active_pass"]["analysis_used"] == 0


# ---------------------------------------------------------------------------
# 期限前メール
# ---------------------------------------------------------------------------

def test_expiry_notice_is_sent_once_and_only_when_enabled(client, db, outbox, monkeypatch):
    import pass_service

    with db.get_bind().connect() as conn:
        conn.execute(text("UPDATE passes SET expiry_notified_at = now() WHERE expiry_notified_at IS NULL"))
        conn.commit()

    soon = register(client)
    soon_pass = give_pass(db, soon, used=12, ends_in_days=5, started_days_ago=85)
    later = register(client)
    give_pass(db, later, ends_in_days=30, started_days_ago=60)
    used_up = register(client)
    give_pass(db, used_up, used=40, ends_in_days=3, started_days_ago=87)

    # スイッチが入るまでは送らない
    assert pass_service.send_expiry_notices() == 0
    assert [m for m in outbox if "有効期間" in m["subject"]] == []

    monkeypatch.setenv("PASS_EXPIRY_EMAILS_ENABLED", "true")
    assert pass_service.send_expiry_notices() == 1
    mails = [m for m in outbox if "有効期間" in m["subject"]]
    assert [m["to"] for m in mails] == [soon["email"]]
    assert mails[0]["subject"] == "【Coachmark】ICF試験対策 90日パスの有効期間がまもなく終了します"
    assert "残りの利用回数は、分析28回分です。" in mails[0]["text"]
    assert "https://app.test/dashboard" in mails[0]["text"]

    # 2回目は送らない
    assert pass_service.send_expiry_notices() == 0
    assert len([m for m in outbox if "有効期間" in m["subject"]]) == 1
    assert passes_of(db, soon)[0].expiry_notified_at is not None
    assert passes_of(db, soon)[0].id == soon_pass


def test_expiry_notice_is_retried_when_sending_fails(client, db, monkeypatch):
    import email_utils
    import pass_service

    with db.get_bind().connect() as conn:
        conn.execute(text("UPDATE passes SET expiry_notified_at = now() WHERE expiry_notified_at IS NULL"))
        conn.commit()
    user = register(client)
    give_pass(db, user, ends_in_days=2, started_days_ago=88)

    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    monkeypatch.setenv("PASS_EXPIRY_EMAILS_ENABLED", "true")
    monkeypatch.setattr(email_utils, "send_email", lambda *a, **k: False)
    assert pass_service.send_expiry_notices() == 0
    assert passes_of(db, user)[0].expiry_notified_at is None   # 送れなかったら印を外す

    monkeypatch.setattr(email_utils, "send_email", lambda *a, **k: True)
    assert pass_service.send_expiry_notices() == 1


# ---------------------------------------------------------------------------
# 計測(週次スナップショット)
# ---------------------------------------------------------------------------

def test_metrics_report_counts_passes_and_adds_them_to_revenue(client, db):
    import models

    with db.get_bind().connect() as conn:
        conn.execute(text("UPDATE analysis_jobs SET pass_id = NULL"))
        conn.execute(text("DELETE FROM passes"))
        conn.execute(text("DELETE FROM credits WHERE reason = 'purchase'"))
        conn.commit()

    # クレジットを買ってからパスを買った人(転換)。使用 6回分
    converted = register(client)
    db.add(models.Credit(user_id=converted["id"], amount=3, reason="purchase", amount_jpy=1400,
                         created_at=utcnow() - timedelta(minutes=5)))
    db.commit()
    give_pass(db, converted, used=6)
    # パスだけ買った人。使用 10回分
    direct = register(client)
    give_pass(db, direct, used=10)
    # 期限切れのあと、買い直した人
    renewed = register(client)
    give_pass(db, renewed, used=40, ends_in_days=-2, started_days_ago=92)
    give_pass(db, renewed, used=0)
    # 期限切れのまま、買い直していない人
    lapsed = register(client)
    give_pass(db, lapsed, used=3, ends_in_days=-1, started_days_ago=91)

    metrics = load_metrics_script()
    with db.get_bind().connect() as conn:
        report = metrics.build(conn)

    def row(label):
        return next(l for l in report.splitlines() if l.startswith(f"| {label}"))

    assert "| 5 / 5 |" in row("パス購入数 累計 / 7日")
    assert "¥39,000" in row("パス売上 累計")
    assert "| 3 |" in row("有効なパス")
    assert "11.8 / 40" in row("パス1本あたりの分析回数分")          # (6+10+40+0+3)/5
    assert "| 1 / 4 |" in row("パス購入者のうち、先にクレジットを買っていた人")
    assert "| 1 / 2 |" in row("期限切れパスの持ち主のうち、再購入した人")
    this_month = utcnow().strftime("%Y-%m")
    # クレジット ¥1,400 + パス ¥39,000
    assert "¥40,400" in row(f"売上 {this_month}")
