"""分析ジョブの受付〜完了・失敗・打ち切り・通知の結合テスト。

ローカルの使い捨てPostgresを使う(conftest.py 参照)。音声変換・文字起こし・AI分析・PDF生成・
メール送信はすべて差し替えるので、外部への通信はしない。
"""

import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.db

NEW_JOB_COLUMNS = (
    "analysis_tier", "stage", "original_filename", "file_size_bytes",
    "notified_at", "dismissed_at", "reported_at", "refunded_credits",
)


def utcnow():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# 準備: 旧スキーマ(この変更の前)の状態を作ってから、起動時処理を通す
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def legacy():
    """旧スキーマにデータを入れた状態を作り、そのIDを返す(起動前)"""
    import models
    from database import Base, engine, SessionLocal

    assert engine.url.host in ("localhost", "127.0.0.1", "::1"), "本番DBにつながっています"

    Base.metadata.drop_all(bind=engine)
    with engine.connect() as conn:
        conn.execute(text("DROP TYPE IF EXISTS icf_level_enum, credit_reason_enum, job_status_enum CASCADE"))
        conn.commit()
    Base.metadata.create_all(bind=engine)
    with engine.connect() as conn:
        # この変更で足す列・テーブルを外して、変更前の形にする
        conn.execute(text("ALTER TABLE users DROP COLUMN first_analysis_at"))
        for col in NEW_JOB_COLUMNS:
            conn.execute(text(f"ALTER TABLE analysis_jobs DROP COLUMN {col}"))
        conn.execute(text("DROP TABLE upload_attempts"))
        conn.commit()

        def add_user(name, credits=1):
            uid = uuid.uuid4()
            conn.execute(text(
                "INSERT INTO users (id, name, email, icf_level, credits, is_admin, role, mentor_status, "
                "signup_method, created_at) VALUES (:id, :n, :e, 'none', :c, false, 'user', 'none', 'password', :t)"
            ), {"id": uid, "n": name, "e": f"{name}@example.test", "c": credits, "t": utcnow() - timedelta(days=200)})
            return uid

        ids = {
            "with_session": add_user("legacy-session"),
            "job_only": add_user("legacy-job-only"),      # sessions は180日で消えた人
            "credit_only": add_user("legacy-credit-only"),  # ジョブ記録の導入前に分析した人
            "never": add_user("legacy-never"),
            "stale": add_user("legacy-stale", credits=0),  # 処理中のまま再起動された人
        }
        session_at = utcnow() - timedelta(days=30)
        job_done_at = utcnow() - timedelta(days=190)
        conn.execute(text(
            "INSERT INTO sessions (id, user_id, duration_seconds, coach_ratio, avg_score, created_at) "
            "VALUES (:id, :u, 60, 40, 3.5, :t)"
        ), {"id": uuid.uuid4(), "u": ids["with_session"], "t": session_at})
        conn.execute(text(
            "INSERT INTO analysis_jobs (id, user_id, status, created_at, updated_at) "
            "VALUES (:id, :u, 'completed', :t, :t)"
        ), {"id": uuid.uuid4(), "u": ids["job_only"], "t": job_done_at})
        conn.execute(text(
            "INSERT INTO credits (id, user_id, amount, reason, created_at) VALUES (:id, :u, -1, 'analysis', :t)"
        ), {"id": uuid.uuid4(), "u": ids["credit_only"], "t": utcnow() - timedelta(days=250)})
        ids["stale_job"] = uuid.uuid4()
        conn.execute(text(
            "INSERT INTO analysis_jobs (id, user_id, status, created_at, updated_at) "
            "VALUES (:id, :u, 'processing', :t, :t)"
        ), {"id": ids["stale_job"], "u": ids["stale"], "t": utcnow() - timedelta(minutes=3)})
        conn.commit()
    ids["session_at"] = session_at
    ids["job_done_at"] = job_done_at
    return ids


@pytest.fixture(scope="module")
def client(legacy):
    """起動時処理(マイグレーション・埋め戻し・中断ジョブの処理)を通したアプリ"""
    from fastapi.testclient import TestClient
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


@pytest.fixture()
def outbox(monkeypatch):
    """送信されるはずのメールを横取りする。実際には送らない"""
    import email_utils

    sent = []

    def fake_send(to, subject, html_body, text=None, reply_to=None, headers=None, from_name=None):
        sent.append({"to": to, "subject": subject, "html": html_body, "text": text or "", "from_name": from_name})
        return True

    monkeypatch.setattr(email_utils, "send_email", fake_send)
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    monkeypatch.setenv("ANALYSIS_EMAILS_ENABLED", "true")
    monkeypatch.setenv("ADMIN_NOTIFY_EMAIL", "ops@example.test")
    return sent


@pytest.fixture()
def pipeline(monkeypatch, tmp_path):
    """音声変換・文字起こし・AI分析・PDF生成・インサイト生成を差し替える。

    hooks["analyze"] に関数を入れると、AI分析の代わりにそれが呼ばれる。
    """
    from modules import analyzer, converter, insights, reporter, transcriber

    hooks = {"analyze": None, "stages": []}

    def fake_convert(path):
        return path, False

    def fake_transcribe(path):
        return {
            "utterances": [{"speaker": "A", "text": "こんにちは", "start": 0}],
            "coach_word_count": 40, "client_word_count": 60, "duration_seconds": 1800.0,
        }

    def fake_analyze(utterances, **kwargs):
        if hooks["analyze"]:
            return hooks["analyze"](utterances, **kwargs)
        return {"competencies": [{"id": 1, "name": "c1", "score": 4.0}], "overall_summary": "ok"}

    def fake_report(analysis, transcription, output_dir, **kwargs):
        pdf = Path(output_dir) / "report.pdf"
        pdf.write_bytes(b"%PDF-test")
        return pdf

    monkeypatch.setattr(converter, "convert_to_mp3", fake_convert)
    monkeypatch.setattr(transcriber, "transcribe", fake_transcribe)
    monkeypatch.setattr(analyzer, "analyze_session", fake_analyze)
    monkeypatch.setattr(reporter, "generate_report", fake_report)
    monkeypatch.setattr(insights, "generate_profile_insight", lambda sessions_data: None)
    return hooks


# ---------------------------------------------------------------------------
# 小道具
# ---------------------------------------------------------------------------

def register(client, credits=None, referral_code=None):
    """利用者を1人作ってログイン状態(ヘッダー)を返す"""
    from database import SessionLocal
    import models

    email = f"user-{uuid.uuid4().hex[:10]}@example.test"
    res = client.post("/api/auth/register", json={
        "name": "テスト太郎", "email": email, "password": "password123",
        "icf_level": "none", "referral_code": referral_code,
    })
    assert res.status_code == 200, res.text
    headers = {"Authorization": f"Bearer {res.json()['access_token']}"}
    me = client.get("/api/auth/me", headers=headers).json()
    if credits is not None:
        s = SessionLocal()
        s.query(models.User).filter(models.User.id == me["id"]).update({models.User.credits: credits})
        s.commit()
        s.close()
    return {"headers": headers, "id": me["id"], "email": email, "referral_code": me["referral_code"]}


def upload(client, user, tier="standard", name="session.m4a", content=b"x" * 2048, attempt_id=None):
    data = {"session_type": "initial", "analysis_tier": tier}
    if attempt_id:
        data["attempt_id"] = attempt_id
    return client.post(
        "/api/analyze", headers=user["headers"], data=data,
        files={"file": (name, io.BytesIO(content), "audio/mp4")},
    )


def me(client, user):
    return client.get("/api/auth/me", headers=user["headers"]).json()


def job_status(client, user, job_id):
    return client.get(f"/api/analyze/status/{job_id}", headers=user["headers"]).json()


def active(client, user):
    res = client.get("/api/analyze/jobs/active", headers=user["headers"])
    assert res.status_code == 200, res.text
    return res.json()


def credit_rows(db, user_id, reason):
    import models

    db.expire_all()
    return [
        c.amount for c in db.query(models.Credit)
        .filter(models.Credit.user_id == user_id, models.Credit.reason == reason).all()
    ]


def insert_job(db, user_id, status="processing", tier="deep", minutes_ago=0, **extra):
    import models

    t = utcnow() - timedelta(minutes=minutes_ago)
    job = models.AnalysisJob(
        user_id=user_id, status=status, analysis_tier=tier, original_filename="old.mp4",
        file_size_bytes=1234, created_at=t, updated_at=t, **extra,
    )
    db.add(job)
    db.commit()
    return job.id


# ---------------------------------------------------------------------------
# 起動時: マイグレーション・埋め戻し・中断ジョブ
# ---------------------------------------------------------------------------

def test_startup_adds_columns_and_backfills_first_analysis(client, db, legacy):
    import models

    cols = {r[0] for r in db.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'analysis_jobs'"
    ))}
    assert set(NEW_JOB_COLUMNS) <= cols
    assert db.execute(text("SELECT to_regclass('upload_attempts')")).scalar() is not None

    def first(key):
        return db.query(models.User).filter(models.User.id == legacy[key]).first().first_analysis_at

    # sessions がある人 / sessions は消えたが完了ジョブがある人 は埋まる
    assert abs((first("with_session") - legacy["session_at"].replace(tzinfo=None)).total_seconds()) < 1
    assert abs((first("job_only") - legacy["job_done_at"].replace(tzinfo=None)).total_seconds()) < 1
    # クレジットの記録しか無い人は、自動では埋めない(一覧を確認してからスクリプトで埋める)
    assert first("credit_only") is None
    assert first("never") is None


def test_startup_fails_interrupted_job_and_refunds_one_for_legacy_tier(client, db, legacy):
    import models

    job = db.query(models.AnalysisJob).filter(models.AnalysisJob.id == legacy["stale_job"]).first()
    assert job.status == "failed"
    assert job.refunded_credits == 1  # ティアが NULL の旧ジョブは standard 扱い
    assert job.error_message.startswith("サーバーの都合で分析が中断されました。")
    user = db.query(models.User).filter(models.User.id == legacy["stale"]).first()
    assert user.credits == 1
    assert credit_rows(db, legacy["stale"], "refund") == [1]


def test_backfill_is_idempotent(client, db, legacy):
    import main
    import models

    before = db.query(models.User).filter(models.User.id == legacy["with_session"]).first().first_analysis_at
    main._backfill_first_analysis_at()
    db.expire_all()
    after = db.query(models.User).filter(models.User.id == legacy["with_session"]).first().first_analysis_at
    assert before == after


# ---------------------------------------------------------------------------
# 完了
# ---------------------------------------------------------------------------

def test_completed_analysis_sets_first_analysis_and_sends_one_mail(client, db, outbox, pipeline):
    import models

    user = register(client)
    assert me(client, user)["first_analysis_at"] is None

    attempt = client.post("/api/analyze/attempts", headers=user["headers"], json={
        "file_ext": ".M4A", "file_size_bytes": 2048, "analysis_tier": "standard",
    }).json()
    assert attempt["status"] == "started"

    res = upload(client, user, attempt_id=attempt["attempt_id"])
    assert res.status_code == 202, res.text
    job_id = res.json()["job_id"]

    status = job_status(client, user, job_id)
    assert status["status"] == "completed" and status["session_id"] and status["stage"] is None
    assert me(client, user)["credits"] == 0
    assert me(client, user)["first_analysis_at"] is not None

    job = db.query(models.AnalysisJob).filter(models.AnalysisJob.id == job_id).first()
    assert (job.analysis_tier, job.original_filename, job.file_size_bytes) == ("standard", "session.m4a", 2048)
    assert job.notified_at is not None

    # 試行は受付済みになり、ジョブとつながる
    got = client.get(f"/api/analyze/attempts/{attempt['attempt_id']}", headers=user["headers"]).json()
    assert got["status"] == "accepted" and got["job_id"] == job_id
    row = db.query(models.UploadAttempt).filter(models.UploadAttempt.id == attempt["attempt_id"]).first()
    assert row.file_ext == "m4a"

    # 完了メールは1通だけ。初回の段落つき。スコアは本文に入れない
    mails = [m for m in outbox if m["to"] == user["email"]]
    assert len(mails) == 1
    assert mails[0]["subject"] == "【Coachmark】分析が完了しました"
    assert f"https://app.test/report/{status['session_id']}" in mails[0]["text"]
    assert "はじめての分析、おつかれさまでした。" in mails[0]["text"]
    assert mails[0]["from_name"] == "Coachmark"
    assert not [m for m in outbox if m["to"] == "ops@example.test"]

    # もう一度通知処理が走っても、2通目は送らない
    import job_service
    job_service.notify_user_job_result(uuid.UUID(job_id))
    assert len([m for m in outbox if m["to"] == user["email"]]) == 1

    # 完了済みは「状況」に出さない
    assert active(client, user) == {"job": None, "email_notifications": True}


def test_second_analysis_is_not_first_and_referral_bonus_is_paid_once(client, db, outbox, pipeline):
    import models

    referrer = register(client)
    user = register(client, credits=2, referral_code=referrer["referral_code"])

    assert upload(client, user).status_code == 202
    assert credit_rows(db, referrer["id"], "referral") == [1]
    first_at = me(client, user)["first_analysis_at"]

    # 2回目: 初回ではない。sessions を全部消しても(=180日経過)、紹介ボーナスは再付与しない
    db.query(models.AnalysisJob).filter(models.AnalysisJob.user_id == user["id"]).update(
        {models.AnalysisJob.session_id: None})
    db.query(models.Session).filter(models.Session.user_id == user["id"]).delete()
    db.commit()
    assert upload(client, user).status_code == 202
    assert credit_rows(db, referrer["id"], "referral") == [1]
    assert me(client, user)["first_analysis_at"] == first_at

    mails = [m for m in outbox if m["to"] == user["email"]]
    assert len(mails) == 2
    assert "はじめての分析" in mails[0]["text"] and "はじめての分析" not in mails[1]["text"]


def test_emails_disabled_by_default_sends_nothing_to_user(client, db, outbox, pipeline, monkeypatch):
    monkeypatch.delenv("ANALYSIS_EMAILS_ENABLED")
    user = register(client)
    res = upload(client, user)
    assert job_status(client, user, res.json()["job_id"])["status"] == "completed"
    assert outbox == []
    assert active(client, user)["email_notifications"] is False


def test_mail_failure_does_not_undo_the_result(client, db, outbox, pipeline, monkeypatch):
    import email_utils

    def boom(*args, **kwargs):
        raise RuntimeError("mail provider down")

    monkeypatch.setattr(email_utils, "send_analysis_completed_email", boom)
    user = register(client)
    res = upload(client, user)
    status = job_status(client, user, res.json()["job_id"])
    assert status["status"] == "completed" and status["session_id"]
    assert me(client, user)["first_analysis_at"] is not None


# ---------------------------------------------------------------------------
# 失敗
# ---------------------------------------------------------------------------

def test_failed_deep_analysis_refunds_two_and_notifies(client, db, outbox, pipeline):
    import models

    def broken(utterances, **kwargs):
        raise json.JSONDecodeError("Expecting ',' delimiter", '{"a": 1 "b": 2}', 8)

    pipeline["analyze"] = broken
    user = register(client, credits=2)
    res = upload(client, user, tier="deep", name="deep.mp4")
    job_id = res.json()["job_id"]

    status = job_status(client, user, job_id)
    assert status["status"] == "failed"
    # 画面の文言: 日本語の理由 + 返却の一文。Python のエラー文は出さない
    assert status["error_message"] == (
        "AIの分析結果を正しく受け取れませんでした。クレジットは返却済みです。時間をおいてもう一度お試しください。"
    )
    assert "Expecting" not in status["error_message"]
    assert me(client, user)["credits"] == 2
    assert credit_rows(db, user["id"], "refund") == [2]
    assert me(client, user)["first_analysis_at"] is None

    job = db.query(models.AnalysisJob).filter(models.AnalysisJob.id == job_id).first()
    assert job.refunded_credits == 2 and job.stage == "analyzing"

    user_mails = [m for m in outbox if m["to"] == user["email"]]
    assert len(user_mails) == 1
    assert user_mails[0]["subject"] == "【Coachmark】分析を完了できませんでした(クレジットは返却済みです)"
    assert "理由: AIの分析結果を正しく受け取れませんでした。" in user_mails[0]["text"]
    assert "https://app.test/analyze" in user_mails[0]["text"]
    assert "録音の準備ガイド" not in user_mails[0]["text"]       # ガイドの公開前は入れない
    assert "このメールにそのまま返信" not in user_mails[0]["text"]  # 返信先が未設定のときは使わない

    ops = [m for m in outbox if m["to"] == "ops@example.test"]
    assert len(ops) == 1
    assert ops[0]["subject"] == f"[coachmark] 分析失敗 {user['email']} / deep / mp4 0.0MB"
    assert "段階: analyzing" in ops[0]["text"] and "返金: 2" in ops[0]["text"]
    assert "JSONDecodeError" in ops[0]["text"]  # 運営には内部の詳細も送る

    # ダッシュボードに失敗が出る → 報告(1回だけ運営に届く)→ 閉じると消える
    shown = active(client, user)["job"]
    assert shown["job_id"] == job_id and shown["status"] == "failed" and shown["refunded"] is True
    for _ in range(2):
        r = client.post(f"/api/analyze/jobs/{job_id}/report", headers={**user["headers"], "User-Agent": "TestUA/1.0"})
        assert r.status_code == 200
    reports = [m for m in outbox if m["subject"].startswith("[coachmark] 不具合報告")]
    assert len(reports) == 1 and "利用者からの報告: あり(TestUA/1.0)" in reports[0]["text"]
    assert active(client, user)["job"]["reported"] is True

    assert client.post(f"/api/analyze/jobs/{job_id}/dismiss", headers=user["headers"]).status_code == 200
    assert active(client, user)["job"] is None


def test_failed_mail_uses_reply_and_guide_when_configured(client, outbox, pipeline, monkeypatch):
    def broken(utterances, **kwargs):
        raise RuntimeError("文字起こしに失敗しました: no speech")

    pipeline["analyze"] = broken
    monkeypatch.setenv("REPLY_TO_EMAIL", "reply@example.test")
    monkeypatch.setenv("RECORDING_GUIDE_ENABLED", "true")
    user = register(client)
    res = upload(client, user)
    status = job_status(client, user, res.json()["job_id"])
    assert status["error_message"] == "文字起こしに失敗しました: no speech。クレジットは返却済みです。"
    mail = [m for m in outbox if m["to"] == user["email"]][0]
    assert "このメールにそのまま返信してください" in mail["text"]
    assert "https://app.test/guide/recording" in mail["text"]


def test_failure_after_success_hides_the_old_failure(client, db, outbox, pipeline):
    user = register(client, credits=2)

    def broken(utterances, **kwargs):
        raise RuntimeError("一時的な失敗")

    pipeline["analyze"] = broken
    failed_id = upload(client, user).json()["job_id"]
    assert active(client, user)["job"]["job_id"] == failed_id

    pipeline["analyze"] = None
    assert upload(client, user).status_code == 202
    # 失敗のあとに完了した分析があるので、古い失敗はもう出さない
    assert active(client, user)["job"] is None


# ---------------------------------------------------------------------------
# 打ち切り(止まったジョブ)
# ---------------------------------------------------------------------------

def test_sweep_fails_only_old_jobs_and_refunds_by_tier(client, db, outbox):
    import job_service
    import models

    user = register(client, credits=0)
    old_deep = insert_job(db, user["id"], tier="deep", minutes_ago=40, stage="transcribing")
    fresh = insert_job(db, user["id"], tier="standard", minutes_ago=5)

    assert job_service.fail_interrupted_jobs(older_than_minutes=30) == 1
    db.expire_all()
    job = db.query(models.AnalysisJob).filter(models.AnalysisJob.id == old_deep).first()
    assert job.status == "failed" and job.refunded_credits == 2
    assert db.query(models.AnalysisJob).filter(models.AnalysisJob.id == fresh).first().status == "processing"
    assert me(client, user)["credits"] == 2

    status = job_status(client, user, old_deep)
    assert status["error_message"] == (
        "サーバーの都合で分析が中断されました。クレジットは返却済みです。お手数ですが、もう一度アップロードしてください。"
    )
    assert len([m for m in outbox if m["to"] == user["email"]]) == 1
    assert len([m for m in outbox if m["to"] == "ops@example.test"]) == 1

    # 2回続けて走っても、返却もメールも増えない
    assert job_service.fail_interrupted_jobs(older_than_minutes=30) == 0
    assert credit_rows(db, user["id"], "refund") == [2]
    assert len([m for m in outbox if m["to"] == user["email"]]) == 1

    # 起動時は、新しいジョブも含めてすべて中断扱いにする
    assert job_service.fail_interrupted_jobs() == 1
    assert me(client, user)["credits"] == 3


def test_job_that_finishes_after_being_swept_is_completed_without_recharging(client, db, outbox, pipeline):
    import job_service

    def slow_then_ok(utterances, **kwargs):
        # 分析の途中で打ち切りが入る(返却される)
        assert job_service.fail_interrupted_jobs() == 1
        return {"competencies": [{"id": 1, "name": "c1", "score": 3.0}]}

    pipeline["analyze"] = slow_then_ok
    user = register(client, credits=2)
    job_id = upload(client, user, tier="deep").json()["job_id"]

    status = job_status(client, user, job_id)
    assert status["status"] == "completed" and status["session_id"] and status["error_message"] is None
    assert me(client, user)["credits"] == 2          # 返却済み。再徴収しない
    assert credit_rows(db, user["id"], "refund") == [2]
    subjects = [m["subject"] for m in outbox if m["to"] == user["email"]]
    assert subjects == [
        "【Coachmark】分析を完了できませんでした(クレジットは返却済みです)",
        "【Coachmark】分析が完了しました",
    ]


def test_failure_after_being_swept_refunds_only_once(client, db, outbox, pipeline):
    import job_service

    def swept_then_fails(utterances, **kwargs):
        assert job_service.fail_interrupted_jobs() == 1
        raise RuntimeError("あとから失敗")

    pipeline["analyze"] = swept_then_fails
    user = register(client, credits=1)
    job_id = upload(client, user).json()["job_id"]
    assert job_status(client, user, job_id)["status"] == "failed"
    assert me(client, user)["credits"] == 1
    assert credit_rows(db, user["id"], "refund") == [1]
    assert len([m for m in outbox if m["to"] == user["email"]]) == 1


# ---------------------------------------------------------------------------
# 受付の検証・アップロードの試行
# ---------------------------------------------------------------------------

def test_upload_validation(client, db, pipeline):
    user = register(client)
    assert upload(client, user, name="notes.txt").status_code == 400
    assert upload(client, user, content=b"").status_code == 400
    assert upload(client, user, tier="mega").status_code == 400
    assert me(client, user)["credits"] == 1  # 断られた受付ではクレジットを減らさない

    res = upload(client, user, tier="deep")  # 1クレジットしか無い
    assert res.status_code == 402
    assert "クレジットが不足しています" in res.json()["detail"]
    assert me(client, user)["credits"] == 1


def test_upload_is_streamed_to_disk_with_exact_size(client, db, pipeline, monkeypatch):
    import models
    from routers import analyze as analyze_router

    monkeypatch.setattr(analyze_router, "UPLOAD_CHUNK_BYTES", 1000)
    user = register(client)
    res = upload(client, user, content=b"a" * 3500)
    assert res.status_code == 202
    job = db.query(models.AnalysisJob).filter(models.AnalysisJob.id == res.json()["job_id"]).first()
    assert job.file_size_bytes == 3500

    # 上限を超えたら受け付けない(クレジットも減らさない)
    monkeypatch.setattr(analyze_router, "MAX_UPLOAD_BYTES", 3000)
    user2 = register(client)
    res = upload(client, user2, content=b"a" * 3500)
    assert res.status_code == 400 and "500MB以下" in res.json()["detail"]
    assert me(client, user2)["credits"] == 1


def test_attempt_lifecycle(client, db, outbox):
    import job_service
    import models

    user = register(client)
    other = register(client)
    attempt = client.post("/api/analyze/attempts", headers=user["headers"], json={
        "file_ext": "mp4", "file_size_bytes": 300 * 1024 * 1024, "analysis_tier": "standard",
    }).json()
    aid = attempt["attempt_id"]

    # 他人の試行は見えない・書けない
    assert client.get(f"/api/analyze/attempts/{aid}", headers=other["headers"]).status_code == 404
    assert client.patch(f"/api/analyze/attempts/{aid}", headers=other["headers"],
                        json={"status": "failed"}).status_code == 404
    # failed 以外は受け付けない
    assert client.patch(f"/api/analyze/attempts/{aid}", headers=user["headers"],
                        json={"status": "accepted"}).status_code == 400

    res = client.patch(f"/api/analyze/attempts/{aid}", headers=user["headers"],
                       json={"status": "failed", "error_detail": "network HTTP 0 " + "x" * 600})
    assert res.json()["status"] == "failed"
    row = db.query(models.UploadAttempt).filter(models.UploadAttempt.id == aid).first()
    assert len(row.error_detail) == 500

    # アップロード中の失敗も報告できる(1回だけ運営に届く)
    for _ in range(2):
        assert client.post(f"/api/analyze/attempts/{aid}/report",
                           headers={**user["headers"], "User-Agent": "TestUA/2.0"}).status_code == 200
    reports = [m for m in outbox if "不具合報告(アップロード)" in m["subject"]]
    assert len(reports) == 1 and "mp4 300.0MB" in reports[0]["subject"]
    assert "画面が受け取ったエラー: network HTTP 0" in reports[0]["text"]

    # 放置された試行は60分で abandoned になる。新しいものは started のまま
    old = models.UploadAttempt(user_id=user["id"], status="started",
                               created_at=utcnow() - timedelta(minutes=61))
    new = models.UploadAttempt(user_id=user["id"], status="started")
    db.add_all([old, new])
    db.commit()
    old_id, new_id = old.id, new.id
    assert job_service.mark_abandoned_attempts() >= 1
    db.expire_all()
    assert db.query(models.UploadAttempt).filter(models.UploadAttempt.id == old_id).first().status == "abandoned"
    assert db.query(models.UploadAttempt).filter(models.UploadAttempt.id == new_id).first().status == "started"


def test_other_users_job_is_not_visible(client, db, pipeline):
    user = register(client)
    other = register(client)
    job_id = upload(client, user).json()["job_id"]
    assert client.get(f"/api/analyze/status/{job_id}", headers=other["headers"]).status_code == 404
    assert client.post(f"/api/analyze/jobs/{job_id}/report", headers=other["headers"]).status_code == 404
    assert client.post(f"/api/analyze/jobs/{job_id}/dismiss", headers=other["headers"]).status_code == 404
    assert client.get("/api/analyze/jobs/active").status_code in (401, 403)


def test_processing_job_is_reported_with_stage(client, db):
    user = register(client)
    job_id = insert_job(db, user["id"], tier="standard", minutes_ago=2, stage="transcribing")
    shown = active(client, user)["job"]
    assert shown["job_id"] == str(job_id)
    assert (shown["status"], shown["stage"], shown["original_filename"]) == ("processing", "transcribing", "old.mp4")
    assert job_status(client, user, job_id)["stage"] == "transcribing"


# ---------------------------------------------------------------------------
# 前回分析の要約(差分コメント用)
# ---------------------------------------------------------------------------

def test_prev_summary_covers_only_the_last_analysis(client, db, pipeline):
    """AIに渡す「前回」は直前の1件だけ。前々回との比較(前回の差分コメント)は渡さない"""
    seen = []

    def analyze(utterances, **kwargs):
        prev_summary = kwargs.get("prev_summary")
        seen.append(prev_summary)
        result = {
            "competencies": [{"id": 1, "name": "c1", "score": 4.0}],
            "overall_summary": "ok",
            "strengths_improvements": {
                "strengths": [], "improvements": [f"改善指摘その{len(seen)}"], "overall_comment": "",
            },
        }
        if prev_summary:
            result["diff_comment"] = f"差分コメントその{len(seen)}"
        return result

    pipeline["analyze"] = analyze
    user = register(client, credits=3)
    for _ in range(3):
        assert upload(client, user).status_code == 202

    assert seen[0] is None
    assert "改善指摘その1" in seen[1]
    # 3回目に渡るのは2回目の要約だけ。1回目の指摘も、2回目の差分コメントも入らない
    assert "改善指摘その2" in seen[2]
    assert "改善指摘その1" not in seen[2] and "差分コメント" not in seen[2]
    # 同じクライアントとは限らないことを伝える
    assert "同じクライアントとのセッションとは限りません" in seen[2]
