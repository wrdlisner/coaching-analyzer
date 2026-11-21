"""結合テストの共通設定。

テストは必ずローカルの使い捨てPostgresに向ける(本番DBには絶対につながない)。
backend/.env には本番の DATABASE_URL が入っているため、アプリのモジュールを読み込む前に
TEST_DATABASE_URL で上書きし、接続先が localhost であることを確かめる。

準備(例):
  docker run -d --name coachmark-test-pg -e POSTGRES_PASSWORD=test -e POSTGRES_DB=coachmark_test \
      -p 55432:5432 postgres:16-alpine
実行:
  cd backend
  TEST_DATABASE_URL=postgresql://postgres:test@localhost:55432/coachmark_test python -m pytest tests
TEST_DATABASE_URL が無いとき、DBを使うテストはスキップする。
"""

import os
import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _is_local(url: str) -> bool:
    try:
        return make_url(url).host in _LOCAL_HOSTS
    except Exception:
        return False


if TEST_DATABASE_URL:
    if not _is_local(TEST_DATABASE_URL):
        raise RuntimeError("TEST_DATABASE_URL は localhost のDBだけを指定できます")
    # database.py の load_dotenv() は既存の環境変数を上書きしないので、先に入れておく
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
    # 本番のDBは UTC。日時の列は timestamp(タイムゾーン無し)なので、接続のタイムゾーンが
    # UTC でないと保存される時刻がずれる。テスト用DBの設定に関係なく UTC でつなぐ
    os.environ["PGTZ"] = "UTC"
    os.environ.setdefault("SECRET_KEY", "test-secret-key")
    os.environ["FRONTEND_URL"] = "https://app.test"
    for name in ("RESEND_API_KEY", "ANALYSIS_EMAILS_ENABLED", "ADMIN_NOTIFY_EMAIL",
                 "REPLY_TO_EMAIL", "RECORDING_GUIDE_ENABLED", "JOB_STUCK_MINUTES",
                 "SAMPLE_REPORT_ENABLED", "ONBOARDING_REMINDERS_ENABLED", "REMINDER_SIGNUP_SINCE",
                 "REACTIVATION_EMAILS_ENABLED", "API_PUBLIC_URL"):
        os.environ.pop(name, None)


def pytest_collection_modifyitems(config, items):
    if TEST_DATABASE_URL:
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL が未設定(ローカルのテスト用Postgresが必要)")
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)


def pytest_configure(config):
    config.addinivalue_line("markers", "db: ローカルのテスト用Postgresを使うテスト")
