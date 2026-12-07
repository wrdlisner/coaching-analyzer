"""未分析の人へのご案内メール(R1・R2・E1・E2)と配信停止の結合テスト。

ローカルの使い捨てPostgresを使う(conftest.py 参照)。メールは横取りして、実際には送らない。
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.db

R1 = "first_analysis_d1"
R2 = "first_analysis_d3"
E1 = "reactivation_untried"
E2 = "reactivation_failed"


def utcnow():
    return datetime.now(timezone.utc)


@pytest.fixture(scope="module")
def client():
    """この変更の前のスキーマ(配信停止の列・送信記録の表・お詫びの付与の理由と索引が無い)から起動し、
    マイグレーションを通す"""
    from fastapi.testclient import TestClient
    import models  # noqa: F401  表の定義を読み込む(単独で実行しても create_all が表を作るように)
    from database import Base, engine

    assert engine.url.host in ("localhost", "127.0.0.1", "::1"), "本番DBにつながっています"

    Base.metadata.drop_all(bind=engine)
    with engine.connect() as conn:
        conn.execute(text("DROP TYPE IF EXISTS icf_level_enum, credit_reason_enum, job_status_enum CASCADE"))
        conn.commit()
    Base.metadata.create_all(bind=engine)
    with engine.connect() as conn:
        conn.execute(text("ALTER TABLE users DROP COLUMN email_optout_at"))
        conn.execute(text("DROP TABLE email_log"))
        # credit_reason_enum を 'apology' の無い形に作り直す(本番の既存DBと同じ状態)
        conn.execute(text("DROP INDEX uq_credits_apology_user"))
        conn.execute(text("ALTER TABLE credits ALTER COLUMN reason TYPE text"))
        conn.execute(text("DROP TYPE credit_reason_enum"))
        conn.execute(text(
            "CREATE TYPE credit_reason_enum AS ENUM "
            "('analysis', 'feedback', 'bonus', 'referral', 'purchase', 'refund')"
        ))
        conn.execute(text(
            "ALTER TABLE credits ALTER COLUMN reason TYPE credit_reason_enum USING reason::credit_reason_enum"
        ))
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
def clean_slate(client, monkeypatch):
    """前のテストの利用者が宛先に混ざらないよう、全員を対象外(管理者扱い)にしてから始める"""
    import reminder_service
    from database import engine

    with engine.connect() as conn:
        conn.execute(text("UPDATE users SET is_admin = true"))
        conn.commit()
    monkeypatch.setattr(reminder_service, "SEND_INTERVAL_SECONDS", 0)


@pytest.fixture()
def outbox(monkeypatch):
    """送信されるはずのメールを横取りする。fail に宛先を入れると、その宛先だけ送信失敗にする"""
    import email_utils

    class Outbox(list):
        fail = set()

    sent = Outbox()

    def fake_send(to, subject, html_body, text=None, reply_to=None, headers=None, from_name=None):
        if to in sent.fail:
            return False
        sent.append({
            "to": to, "subject": subject, "html": html_body, "text": text or "",
            "headers": headers or {}, "from_name": from_name,
        })
        return True

    monkeypatch.setattr(email_utils, "send_email", fake_send)
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    return sent


@pytest.fixture()
def auto_on(monkeypatch, outbox):
    """自動送信(R1・R2)を有効にする。登録日の下限は30日前"""
    monkeypatch.setenv("ONBOARDING_REMINDERS_ENABLED", "true")
    monkeypatch.setenv("REMINDER_SIGNUP_SINCE", (utcnow() - timedelta(days=30)).isoformat())
    return outbox


def add_user(db, hours_ago=0.0, credits=1, name=None, **fields):
    import models

    user = models.User(
        name=name or "案内 花子",
        email=f"r-{uuid.uuid4().hex[:12]}@example.test",
        password_hash=None,
        icf_level="none",
        credits=credits,
        created_at=utcnow() - timedelta(hours=hours_ago),
        **fields,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def logs(db, user):
    import models

    db.expire_all()
    rows = db.query(models.EmailLog).filter(models.EmailLog.user_id == user.id).all()
    return sorted(r.kind for r in rows)


def credit_rows(db, user):
    """その人の credits の記録を (reason, amount) の一覧で返す"""
    import models

    db.expire_all()
    rows = db.query(models.Credit).filter(models.Credit.user_id == user.id).all()
    return sorted((r.reason, r.amount) for r in rows)


def balance(db, user):
    import models

    db.expire_all()
    return db.get(models.User, user.id).credits


def body_of(mail_text):
    """フッターを除いた本文"""
    return mail_text.split("\n\n-- \n")[0]


def run_auto(now=None):
    import reminder_service

    return reminder_service.send_onboarding_reminders(now=now)


def admin_headers(client, db):
    import models

    email = f"admin-{uuid.uuid4().hex[:10]}@example.test"
    res = client.post("/api/auth/register", json={
        "name": "管理者", "email": email, "password": "password123", "icf_level": "none",
    })
    assert res.status_code == 200, res.text
    db.query(models.User).filter(models.User.email == email).update(
        {models.User.is_admin: True, models.User.first_analysis_at: utcnow()}
    )
    db.commit()
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def member_headers(client):
    email = f"member-{uuid.uuid4().hex[:10]}@example.test"
    res = client.post("/api/auth/register", json={
        "name": "会員", "email": email, "password": "password123", "icf_level": "none",
    })
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}, email


# ---------------------------------------------------------------------------
# 起動時の移行
# ---------------------------------------------------------------------------

def test_migration_adds_optout_column_and_log_table(client):
    from database import engine

    with engine.connect() as conn:
        cols = {r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'"
        ))}
        tables = {r[0] for r in conn.execute(text(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        ))}
    assert "email_optout_at" in cols
    assert "email_log" in tables


def test_migration_adds_apology_reason_and_unique_index(client):
    from database import engine

    with engine.connect() as conn:
        reasons = {r[0] for r in conn.execute(text(
            "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
            "WHERE t.typname = 'credit_reason_enum'"
        ))}
        indexdef = conn.execute(text(
            "SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_credits_apology_user'"
        )).scalar()
    assert "apology" in reasons
    assert indexdef and "UNIQUE" in indexdef and "apology" in indexdef


# ---------------------------------------------------------------------------
# 自動送信のスイッチ
# ---------------------------------------------------------------------------

def test_nothing_is_sent_by_default(db, outbox):
    user = add_user(db, hours_ago=30)
    assert run_auto() == {}
    assert outbox == []
    assert logs(db, user) == []


def test_nothing_is_sent_without_signup_since(db, outbox, monkeypatch):
    monkeypatch.setenv("ONBOARDING_REMINDERS_ENABLED", "true")
    user = add_user(db, hours_ago=30)
    assert run_auto() == {}
    assert outbox == []
    assert logs(db, user) == []


def test_unreadable_signup_since_sends_nothing(db, outbox, monkeypatch):
    monkeypatch.setenv("ONBOARDING_REMINDERS_ENABLED", "true")
    monkeypatch.setenv("REMINDER_SIGNUP_SINCE", "来週から")
    add_user(db, hours_ago=30)
    assert run_auto() == {}
    assert outbox == []


def test_enabled_without_mail_key_sends_nothing(db, monkeypatch):
    monkeypatch.setenv("ONBOARDING_REMINDERS_ENABLED", "true")
    monkeypatch.setenv("REMINDER_SIGNUP_SINCE", (utcnow() - timedelta(days=30)).isoformat())
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    user = add_user(db, hours_ago=30)
    assert run_auto() == {}
    assert logs(db, user) == []


# ---------------------------------------------------------------------------
# R1・R2 の時期と回数
# ---------------------------------------------------------------------------

def test_r1_then_r2_once_each(db, auto_on):
    outbox = auto_on
    day1 = add_user(db, hours_ago=25)
    fresh = add_user(db, hours_ago=23)

    assert run_auto() == {R1: 1}
    assert [m["to"] for m in outbox] == [day1.email]
    assert logs(db, day1) == [R1]
    assert logs(db, fresh) == []

    # 続けてもう一度動かしても増えない
    assert run_auto() == {}
    assert len(outbox) == 1

    # R1 から48時間たつ前は R2 を送らない(登録から72時間は過ぎている)
    assert run_auto(now=utcnow() + timedelta(hours=47)) == {R1: 1}   # fresh の R1 だけ
    assert logs(db, day1) == [R1]

    # R1 から48時間以上・登録から72時間以上で R2
    later = utcnow() + timedelta(hours=49)
    assert run_auto(now=later) == {R2: 1}
    assert logs(db, day1) == [R1, R2]
    assert outbox[-1]["to"] == day1.email

    # 2通送ったら、それ以上は送らない
    assert run_auto(now=utcnow() + timedelta(days=30)) == {R2: 1}   # fresh の R2 だけ
    assert logs(db, day1) == [R1, R2]
    assert [m["to"] for m in outbox].count(day1.email) == 2
    assert [m["to"] for m in outbox].count(fresh.email) == 2


def test_r2_needs_72_hours_since_signup(db, auto_on):
    import models

    user = add_user(db, hours_ago=60)
    # R1 を50時間前に送ったことにする(登録からは60時間)
    db.add(models.EmailLog(user_id=user.id, kind=R1, sent_at=utcnow() - timedelta(hours=50)))
    db.commit()
    assert run_auto() == {}
    assert run_auto(now=utcnow() + timedelta(hours=13)) == {R2: 1}


def test_signups_before_since_are_never_auto_mailed(db, auto_on, monkeypatch):
    monkeypatch.setenv("REMINDER_SIGNUP_SINCE", (utcnow() - timedelta(days=2)).isoformat())
    old = add_user(db, hours_ago=24 * 5)
    new = add_user(db, hours_ago=30)
    assert run_auto() == {R1: 1}
    assert [m["to"] for m in auto_on] == [new.email]
    assert logs(db, old) == []


def test_excluded_people_get_nothing(db, auto_on):
    import models

    analyzed = add_user(db, hours_ago=30, first_analysis_at=utcnow())
    opted_out = add_user(db, hours_ago=30, email_optout_at=utcnow())
    admin = add_user(db, hours_ago=30, is_admin=True)
    busy = add_user(db, hours_ago=30)
    db.add(models.AnalysisJob(user_id=busy.id, status="processing"))
    # ジョブ記録の導入前に分析した人(クレジットの消費記録だけがある)
    credit_only = add_user(db, hours_ago=30, credits=0)
    db.add(models.Credit(user_id=credit_only.id, amount=-1, reason="analysis"))
    # 失敗して返却された人は対象のまま
    refunded = add_user(db, hours_ago=30)
    db.add(models.Credit(user_id=refunded.id, amount=-1, reason="analysis"))
    db.add(models.Credit(user_id=refunded.id, amount=1, reason="refund"))
    db.add(models.AnalysisJob(user_id=refunded.id, status="failed"))
    db.commit()

    assert run_auto() == {R1: 1}
    assert [m["to"] for m in auto_on] == [refunded.email]
    for user in (analyzed, opted_out, admin, busy, credit_only):
        assert logs(db, user) == []

    # 処理中のジョブが終われば(失敗)、次の回に届く
    db.query(models.AnalysisJob).filter(models.AnalysisJob.user_id == busy.id).update(
        {models.AnalysisJob.status: "failed"}
    )
    db.commit()
    assert run_auto() == {R1: 1}
    assert auto_on[-1]["to"] == busy.email


def test_no_more_mail_after_first_analysis(db, auto_on):
    import models

    user = add_user(db, hours_ago=25)
    assert run_auto() == {R1: 1}
    db.query(models.User).filter(models.User.id == user.id).update({models.User.first_analysis_at: utcnow()})
    db.commit()
    assert run_auto(now=utcnow() + timedelta(days=5)) == {}
    assert logs(db, user) == [R1]


def test_failed_send_is_retried_next_run(db, auto_on):
    user = add_user(db, hours_ago=25)
    auto_on.fail = {user.email}
    assert run_auto() == {}
    assert logs(db, user) == []      # 送れなかったら記録を残さない

    auto_on.fail = set()
    assert run_auto() == {R1: 1}
    assert logs(db, user) == [R1]
    assert len(auto_on) == 1


def test_at_most_50_per_run(db, auto_on):
    users = [add_user(db, hours_ago=25 + i * 0.01) for i in range(53)]
    assert run_auto() == {R1: 50}
    assert len(auto_on) == 50
    assert run_auto() == {R1: 3}
    assert len({m["to"] for m in auto_on}) == len(users)


# ---------------------------------------------------------------------------
# 文面の出し分け
# ---------------------------------------------------------------------------

def test_r1_mail_format(db, auto_on, monkeypatch):
    import reminder_service

    monkeypatch.setenv("API_PUBLIC_URL", "https://api.test/")
    user = add_user(db, hours_ago=25, credits=1, name="山田 花子")
    run_auto()
    mail = auto_on[0]

    assert mail["from_name"] == "袖川航平(Coachmark)"
    assert mail["subject"] == "録音が1本あれば、最初の分析を試せます"
    assert mail["text"].startswith("山田 花子 さん")
    assert "登録特典の1クレジットで、通常分析を1回試せます。" in mail["text"]
    assert "https://app.test/analyze" in mail["text"]
    assert "https://app.test/sample-report" in mail["text"]
    # 録音の準備ガイドは公開スイッチが入るまで載せない
    assert "guide/recording" not in mail["text"] and "guide/recording" not in mail["html"]
    # 完了メールを送っていない間は「メールでお知らせ」と書かない
    assert "メール" not in mail["text"].split("-- ")[0].replace("ご案内メール", "")

    sig = reminder_service.unsubscribe_signature(user.id)
    page = f"https://app.test/unsubscribe?u={user.id}&sig={sig}"
    assert page in mail["text"] and page.replace("&", "&amp;") in mail["html"]
    assert "運営: SODEKO" in mail["text"]
    assert "https://app.test/tokusho" in mail["text"]
    assert "ICF公式の評価ではありません" in mail["text"]
    assert mail["headers"] == {
        "List-Unsubscribe": f"<https://api.test/api/email/unsubscribe?u={user.id}&sig={sig}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    # 絵文字・見出しを使わない
    assert "<h1" not in mail["html"] and "<h2" not in mail["html"]


def test_one_click_header_needs_api_url(db, auto_on):
    user = add_user(db, hours_ago=25)
    run_auto()
    headers = auto_on[0]["headers"]
    assert list(headers) == ["List-Unsubscribe"]
    assert headers["List-Unsubscribe"].startswith("<https://app.test/unsubscribe?u=")


def test_wording_follows_settings(monkeypatch):
    import reminder_emails

    def build(kind, credits=1, **extra):
        return reminder_emails.build(
            kind, "田中 太郎", credits, 1, "https://app.test/unsubscribe?u=x&sig=y", **extra
        )

    # 既定: ガイド未公開・完了メールなし・返信先なし
    r1 = build(R1, credits=0)["text"]
    assert "登録特典" not in r1
    assert "3. ダッシュボードでレポートを確認する" in r1
    r2 = build(R2)["text"]
    assert "このメールにそのまま返信" not in r2
    assert "利用規約に記載の連絡先" in r2 and "https://app.test/terms" in r2
    assert "ガイド" not in r2.split("-- ")[0]
    e1 = build(E1)["text"]
    assert "変えたのは2点です。" in e1 and "録音の準備ガイド" not in e1
    assert "登録時の1クレジットは、そのまま残っています。" in e1
    assert "登録時の" not in build(E1, credits=0)["text"]
    e2 = build(E2, credits=3)["text"]
    assert "クレジットは 3 回分残っています。" in e2
    assert "残っています" not in build(E2, credits=0)["text"]
    assert "メールでお知らせ" not in e2
    assert "同じことが起きても気づけるように、次の点を直しました。" in e2
    assert "原因を調べ" not in e2 and "お詫びとして" not in e2
    # お詫びのクレジットを付与した人には、残数の代わりに付与を伝える
    apology = build(E2, credits=1, apology_credit=True)["text"]
    assert "お詫びとして、1回分のクレジットを追加しました。" in apology
    assert "残っています" not in apology
    # お詫びの段落は E2 だけ
    for kind in (R1, R2, E1):
        assert "お詫びとして" not in build(kind, apology_credit=True)["text"]

    # すべて有効にしたとき(下書きどおりの文面)
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    monkeypatch.setenv("ANALYSIS_EMAILS_ENABLED", "true")
    monkeypatch.setenv("RECORDING_GUIDE_ENABLED", "true")
    monkeypatch.setenv("REPLY_TO_EMAIL", "reply@example.test")
    r1 = build(R1)["text"]
    assert "3. 完了のメールを待つ" in r1 and "レポートができたらメールでお知らせします。" in r1
    assert "https://app.test/guide/recording" in r1
    r2 = build(R2)["text"]
    assert "このメールにそのまま返信してください。\n私が読んで返信します。" in r2
    assert "伝え方の例をガイドに載せています。" in r2
    assert "最初の分析についてのご案内は、これで最後です。" in r2
    e1 = build(E1)["text"]
    assert "変えたのは3点です。" in e1 and "3. 録音の準備ガイドを用意しました" in e1
    e2 = build(E2)["text"]
    assert "2. 分析が完了したとき、失敗したときに、メールでお知らせするようになりました" in e2
    assert "アップロードのコツは、ガイドにまとめました。" in e2

    # サンプルレポートのリンクは止められる
    monkeypatch.setenv("SAMPLE_REPORT_ENABLED", "false")
    assert "sample-report" not in build(R1)["text"]


E1_BODY = """田中 太郎 さん

Coachmarkを作っている袖川です。
以前ご登録いただき、ありがとうございます。

登録したまま最初の分析に進んでいない方が多いと分かり、
使い始めの部分を見直しました。変えたのは3点です。

1. アップロードと分析の進み具合が、画面で分かるようになりました
2. 分析が完了すると、メールでお知らせするようになりました
   (アップロードが終われば、ページを閉じても大丈夫です)
3. 録音の準備ガイドを用意しました
   (クライアントへの伝え方の例と、Zoomなどでの録音の方法)

録音の準備ガイド
https://app.test/guide/recording

登録時の1クレジットは、そのまま残っています。
通常分析を1回試せます。

分析を始める
https://app.test/analyze

使いにくいところや分かりにくいところがあれば、
このメールにそのまま返信して教えてください。今後の改善に使います。

袖川航平
Coachmark 開発・運営"""

E2_BODY = """田中 太郎 さん

Coachmarkを作っている袖川です。

記録を確認したところ、以前アップロードいただいた分析が
完了していませんでした。
結果をお届けできず、その場でのご案内も無かったこと、お詫びします。

同じことが起きても気づけるように、次の点を直しました。

1. アップロードと分析の進み具合が、画面で分かるようになりました
2. 分析が完了したとき、失敗したときに、メールでお知らせするようになりました
3. 失敗した場合は、理由と再アップロードの方法を画面に表示するようになりました

もう一度試していただけるなら、こちらからお願いします。

分析を始める
https://app.test/analyze

{credit_line}

アップロードのコツは、ガイドにまとめました。
動画ではなく音声のみのファイルを使うと、速く確実です。

録音の準備ガイド
https://app.test/guide/recording

うまくいかなかったときの状況を覚えていれば、
このメールにそのまま返信して教えてください。原因の特定に使います。

袖川航平
Coachmark 開発・運営"""


def test_e1_e2_match_confirmed_draft(monkeypatch):
    """2026-12-07 に確定した文面(下書き)と、本文が一字一句同じであること"""
    import reminder_emails

    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    monkeypatch.setenv("ANALYSIS_EMAILS_ENABLED", "true")
    monkeypatch.setenv("RECORDING_GUIDE_ENABLED", "true")
    monkeypatch.setenv("REPLY_TO_EMAIL", "reply@example.test")

    def body(kind, credits, **extra):
        mail = reminder_emails.build(kind, "田中 太郎", credits, 1, "https://app.test/unsubscribe?u=x&sig=y", **extra)
        return body_of(mail["text"])

    assert body(E1, 1) == E1_BODY
    assert body(E2, 2) == E2_BODY.format(credit_line="クレジットは 2 回分残っています。")
    assert body(E2, 1, apology_credit=True) == E2_BODY.format(
        credit_line="お詫びとして、1回分のクレジットを追加しました。"
    )


# ---------------------------------------------------------------------------
# 配信停止
# ---------------------------------------------------------------------------

def test_unsubscribe_link_stops_guide_mail_only(client, db, auto_on, monkeypatch):
    import job_service
    import models
    import reminder_service

    user = add_user(db, hours_ago=25)
    sig = reminder_service.unsubscribe_signature(user.id)

    # 署名が違う・他人の署名・壊れたIDは受け付けない
    other = add_user(db, hours_ago=1)
    for bad in (
        {"u": str(user.id), "sig": "0" * 64},
        {"u": str(user.id), "sig": reminder_service.unsubscribe_signature(other.id)},
        {"u": "not-a-uuid", "sig": sig},
        {"u": str(uuid.uuid4()), "sig": sig},
        {},
    ):
        assert client.post("/api/email/unsubscribe", json=bad).status_code == 400
    db.expire_all()
    assert db.get(models.User, user.id).email_optout_at is None

    # 1回の操作で止まる。もう一度押しても同じ
    res = client.post("/api/email/unsubscribe", json={"u": str(user.id), "sig": sig})
    assert res.status_code == 200 and res.json() == {"success": True}
    db.expire_all()
    stopped_at = db.get(models.User, user.id).email_optout_at
    assert stopped_at is not None
    assert client.post("/api/email/unsubscribe", json={"u": str(user.id), "sig": sig}).status_code == 200
    db.expire_all()
    assert db.get(models.User, user.id).email_optout_at == stopped_at

    # ご案内メールは届かなくなる
    assert run_auto() == {}
    assert auto_on == []

    # 分析の完了メールは引き続き届く
    monkeypatch.setenv("ANALYSIS_EMAILS_ENABLED", "true")
    session = models.Session(user_id=user.id, duration_seconds=60, coach_ratio=40, avg_score=3.5)
    db.add(session)
    db.flush()
    job = models.AnalysisJob(user_id=user.id, status="completed", session_id=session.id)
    db.add(job)
    db.commit()
    job_service.notify_user_job_result(job.id, is_first=True)
    assert [m["subject"] for m in auto_on] == ["【Coachmark】分析が完了しました"]
    assert auto_on[0]["to"] == user.email


def test_one_click_unsubscribe_from_mail_client(client, db):
    import models
    import reminder_service

    user = add_user(db, hours_ago=25)
    sig = reminder_service.unsubscribe_signature(user.id)
    # メールソフトは、クエリ文字列つきのURLへフォーム形式でPOSTする
    res = client.post(
        f"/api/email/unsubscribe?u={user.id}&sig={sig}",
        data={"List-Unsubscribe": "One-Click"},
    )
    assert res.status_code == 200
    db.expire_all()
    assert db.get(models.User, user.id).email_optout_at is not None


def test_unsubscribe_signature_is_not_a_login_token(client, db):
    import reminder_service

    headers, email = member_headers(client)
    me = client.get("/api/auth/me", headers=headers).json()
    sig = reminder_service.unsubscribe_signature(me["id"])
    for token in (sig, f"{me['id']}.{sig}", f"{me['id']}:{sig}"):
        res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 401
    # GET では止まらない(リンクを先読みするメールソフトで勝手に止まらないようにする)
    assert client.get(f"/api/email/unsubscribe?u={me['id']}&sig={sig}").status_code == 405
    assert client.get("/api/auth/me", headers=headers).json()["guide_emails"] is True


def test_account_setting_toggle(client, db):
    import models

    headers, email = member_headers(client)
    assert client.get("/api/auth/me", headers=headers).json()["guide_emails"] is True

    res = client.patch("/api/auth/me", headers=headers, json={"guide_emails": False})
    assert res.status_code == 200 and res.json()["guide_emails"] is False
    db.expire_all()
    assert db.query(models.User).filter(models.User.email == email).one().email_optout_at is not None

    # 名前だけの更新では設定が変わらない
    res = client.patch("/api/auth/me", headers=headers, json={"name": "新しい名前"})
    assert res.json()["guide_emails"] is False

    res = client.patch("/api/auth/me", headers=headers, json={"guide_emails": True})
    assert res.json()["guide_emails"] is True
    db.expire_all()
    assert db.query(models.User).filter(models.User.email == email).one().email_optout_at is None


# ---------------------------------------------------------------------------
# 既存の未分析者への再案内(E1・E2)
# ---------------------------------------------------------------------------

def test_reactivation_requires_admin(client, db):
    headers, _ = member_headers(client)
    assert client.post("/api/admin/reactivation", headers=headers, json={}).status_code == 403
    assert client.post("/api/admin/reactivation", json={}).status_code in (401, 403)


def test_reactivation_dry_run_then_send_once(client, db, outbox, monkeypatch):
    import models

    monkeypatch.setenv("REMINDER_SIGNUP_SINCE", (utcnow() - timedelta(days=7)).isoformat())
    admin = admin_headers(client, db)

    untried = add_user(db, hours_ago=24 * 100, credits=1)
    failed = add_user(db, hours_ago=24 * 90, credits=0)
    db.add(models.AnalysisJob(user_id=failed.id, status="failed"))
    cut_off = add_user(db, hours_ago=24 * 80, credits=1)       # 届く前に切れた試行だけがある人
    db.add(models.UploadAttempt(user_id=cut_off.id, status="failed"))
    recent = add_user(db, hours_ago=24 * 2)                    # 下限より後の登録(自動送信の側)
    analyzed = add_user(db, hours_ago=24 * 100, first_analysis_at=utcnow())
    opted_out = add_user(db, hours_ago=24 * 100, email_optout_at=utcnow())
    credit_only = add_user(db, hours_ago=24 * 250, credits=0)
    db.add(models.Credit(user_id=credit_only.id, amount=-1, reason="analysis"))
    busy = add_user(db, hours_ago=24 * 60)
    db.add(models.AnalysisJob(user_id=busy.id, status="processing"))
    db.commit()

    # 既定は dry_run: 一覧を返すだけで送らない
    res = client.post("/api/admin/reactivation", headers=admin, json={})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["dry_run"] is True
    assert [(t["email"], t["label"], t["credits"], t["apology_credit"]) for t in body["targets"]] == [
        (untried.email, "E1", 1, None), (failed.email, "E2", 0, "付与する"), (cut_off.email, "E2", 1, "対象外"),
    ]
    assert all(x["apology_credit"] is None for x in body["excluded"])
    assert body["targets"][0]["registered_at"].endswith("Z")
    assert {(x["email"], x["reason"]) for x in body["excluded"]} == {
        (credit_only.email, "クレジットの消費記録がある(分析済みの可能性)"),
        (busy.email, "処理中の分析がある"),
    }
    listed = {t["email"] for t in body["targets"]} | {x["email"] for x in body["excluded"]}
    assert not listed & {recent.email, analyzed.email, opted_out.email}
    assert outbox == [] and body["sent"] == {}
    for user in (untried, failed, cut_off):
        assert logs(db, user) == []

    # 送信のスイッチが入っていなければ送れない
    res = client.post("/api/admin/reactivation", headers=admin, json={"dry_run": False})
    assert res.status_code == 409
    assert outbox == []
    # 一覧を見ただけ・送れなかっただけでは、お詫びのクレジットは付かない
    assert balance(db, failed) == 0 and credit_rows(db, failed) == []

    # スイッチを入れて送る。上限つきで途中まで送り、残りは再実行で送る
    monkeypatch.setenv("REACTIVATION_EMAILS_ENABLED", "true")
    res = client.post("/api/admin/reactivation", headers=admin, json={"dry_run": False, "limit": 2})
    assert res.status_code == 200, res.text
    assert res.json()["sent"] == {"E1": 1, "E2": 1}
    assert [m["to"] for m in outbox] == [untried.email, failed.email]
    assert outbox[0]["subject"] == "最初の分析がしやすくなりました"
    assert outbox[1]["subject"] == "以前の分析が完了していなかった件のお詫び"
    assert logs(db, untried) == [E1] and logs(db, failed) == [E2]
    # 保有0だった E2 の人には、お詫びの1クレジットを付与し、残数の代わりにそのことを書く
    assert balance(db, failed) == 1 and credit_rows(db, failed) == [("apology", 1)]
    failed_body = body_of(outbox[1]["text"])
    assert "お詫びとして、1回分のクレジットを追加しました。" in failed_body
    assert "残っています" not in failed_body
    # E1 の人には付与しない
    assert balance(db, untried) == 1 and credit_rows(db, untried) == []
    assert "お詫びとして" not in outbox[0]["text"]

    res = client.post("/api/admin/reactivation", headers=admin, json={"dry_run": False})
    assert res.json()["sent"] == {"E2": 1}
    assert outbox[-1]["to"] == cut_off.email
    # 保有1以上の E2 の人には付与せず、残数を書く
    assert balance(db, cut_off) == 1 and credit_rows(db, cut_off) == []
    assert "クレジットは 1 回分残っています。" in outbox[-1]["text"]
    assert "お詫びとして" not in outbox[-1]["text"]

    # もう一度実行しても、誰にも送らない
    res = client.post("/api/admin/reactivation", headers=admin, json={"dry_run": False})
    assert res.json()["sent"] == {} and res.json()["targets"] == []
    assert len(outbox) == 3
    assert balance(db, failed) == 1 and credit_rows(db, failed) == [("apology", 1)]

    # 購入の一覧(売上の集計元)には出ない
    purchases = client.get("/api/admin/purchases", headers=admin).json()
    assert failed.email not in {p["user_email"] for p in purchases}


def test_apology_credit_is_granted_once_even_if_send_fails(client, db, outbox, monkeypatch):
    import models

    monkeypatch.setenv("REACTIVATION_EMAILS_ENABLED", "true")
    admin = admin_headers(client, db)
    user = add_user(db, hours_ago=24 * 90, credits=0)
    db.add(models.AnalysisJob(user_id=user.id, status="failed"))
    db.commit()

    def run(dry_run=False):
        res = client.post("/api/admin/reactivation", headers=admin, json={"dry_run": dry_run})
        assert res.status_code == 200, res.text
        return res.json()

    # 付与したあとで送信に失敗する。送信記録は残らないが、付与は残る
    outbox.fail = {user.email}
    result = run()
    assert result["sent"] == {} and result["failed"] == 1
    assert outbox == [] and logs(db, user) == []
    assert balance(db, user) == 1 and credit_rows(db, user) == [("apology", 1)]

    # 一覧では「付与済み」と出る(保有は1になっている)
    listed = run(dry_run=True)["targets"]
    assert [(t["email"], t["credits"], t["apology_credit"]) for t in listed] == [(user.email, 1, "付与済み")]

    # 失敗が続いても増えない
    assert run()["failed"] == 1
    assert balance(db, user) == 1 and credit_rows(db, user) == [("apology", 1)]

    # 送り直しでは付与せず、文面は「追加しました」のまま(「1 回分残っています」にならない)
    outbox.fail = set()
    assert run()["sent"] == {"E2": 1}
    assert balance(db, user) == 1 and credit_rows(db, user) == [("apology", 1)]
    assert len(outbox) == 1 and outbox[0]["to"] == user.email
    sent_body = body_of(outbox[0]["text"])
    assert "お詫びとして、1回分のクレジットを追加しました。" in sent_body
    assert "残っています" not in sent_body
    assert logs(db, user) == [E2]

    # 送信後に再実行しても、何も起きない
    assert run()["sent"] == {}
    assert balance(db, user) == 1 and len(outbox) == 1


def test_apology_credit_is_not_granted_when_mail_is_not_sent(client, db, outbox):
    import models
    import reminder_service

    # 一覧を出したあとで配信停止・分析完了になった人には、送らず、付与もしない
    opted_out = add_user(db, hours_ago=24 * 90, credits=0, email_optout_at=utcnow())
    analyzed = add_user(db, hours_ago=24 * 90, credits=0, first_analysis_at=utcnow())
    for user in (opted_out, analyzed):
        assert reminder_service._send_one(db, user.id, E2) is False
        assert balance(db, user) == 0 and credit_rows(db, user) == []
        assert logs(db, user) == []
    assert outbox == []

    # 付与の記録に失敗したら送らない(「追加しました」と書いたメールだけが届かないようにする)
    user = add_user(db, hours_ago=24 * 90, credits=0)

    def broken(db, user):
        raise RuntimeError("付与に失敗")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(reminder_service, "_ensure_apology_credit", broken)
        assert reminder_service._send_one(db, user.id, E2) is False
    assert outbox == [] and logs(db, user) == []
    assert balance(db, user) == 0 and credit_rows(db, user) == []

    # E2 以外の種別では、保有0でも付与しない
    for kind in (R1, R2, E1):
        other = add_user(db, hours_ago=24 * 90, credits=0)
        assert reminder_service._send_one(db, other.id, kind) is True
        assert balance(db, other) == 0 and credit_rows(db, other) == []


def test_apology_credit_is_unique_per_user_in_db(client, db):
    """アプリの判定をすり抜けても、DBの一意索引が2件目を止める"""
    import models
    from sqlalchemy.exc import IntegrityError

    user = add_user(db, hours_ago=24 * 90, credits=0)
    db.add(models.Credit(user_id=user.id, amount=1, reason="apology"))
    db.commit()
    db.add(models.Credit(user_id=user.id, amount=1, reason="apology"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    # ほかの理由の記録は何件でも入る
    db.add(models.Credit(user_id=user.id, amount=1, reason="bonus"))
    db.add(models.Credit(user_id=user.id, amount=1, reason="bonus"))
    db.commit()


def test_reactivation_people_are_not_auto_mailed_and_vice_versa(client, db, auto_on, monkeypatch):
    import models

    monkeypatch.setenv("REACTIVATION_EMAILS_ENABLED", "true")
    admin = admin_headers(client, db)

    # 自動の案内を受け取った人は、あとで下限の日時を動かしても再案内の対象にならない
    newcomer = add_user(db, hours_ago=25)
    assert run_auto() == {R1: 1}
    monkeypatch.setenv("REMINDER_SIGNUP_SINCE", utcnow().isoformat())
    res = client.post("/api/admin/reactivation", headers=admin, json={})
    assert newcomer.email not in {t["email"] for t in res.json()["targets"]}

    # 送信に失敗した人は記録が残らず、次の実行で送られる
    old = add_user(db, hours_ago=24 * 40)
    auto_on.fail = {old.email}
    res = client.post("/api/admin/reactivation", headers=admin, json={"dry_run": False})
    assert res.json()["sent"] == {} and res.json()["failed"] == 1
    assert logs(db, old) == []
    auto_on.fail = set()
    res = client.post("/api/admin/reactivation", headers=admin, json={"dry_run": False})
    assert res.json()["sent"] == {"E1": 1}
    assert db.query(models.EmailLog).filter(models.EmailLog.user_id == old.id).count() == 1
