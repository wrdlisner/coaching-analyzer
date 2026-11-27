"""
users.first_analysis_at の埋め戻し(クレジットの消費記録しか残っていない人の分)

sessions も、完了した analysis_jobs も無いが、credits の analysis 件数が refund 件数を
上回るユーザーが対象。analysis_jobs の記録が始まる前(2026-03-19 より前)に分析した人がこれに当たる。
起動時の自動埋め戻し(main.py の _backfill_first_analysis_at)は、この人たちを埋めない。

使い方:
  cd backend
  DATABASE_URL=postgresql://... python scripts/backfill_first_analysis_from_credits.py            # 一覧を出すだけ
  DATABASE_URL=postgresql://... python scripts/backfill_first_analysis_from_credits.py --apply    # 一覧を確認してから

--apply を付けたときだけ書き込む(first_analysis_at IS NULL の行だけ。何度走っても結果は同じ)。
入れる値は、その人の analysis 記録のうち最も古い日時。
"""

import argparse
import os
import sys

from sqlalchemy import create_engine, text

CANDIDATES_SQL = """
    SELECT u.id, u.email, u.created_at, c.first_analysis, c.analysis_n, c.refund_n
    FROM users u
    JOIN (
        SELECT user_id,
               min(created_at) FILTER (WHERE reason = 'analysis') AS first_analysis,
               count(*) FILTER (WHERE reason = 'analysis') AS analysis_n,
               count(*) FILTER (WHERE reason = 'refund') AS refund_n
        FROM credits GROUP BY user_id
    ) c ON c.user_id = u.id
    WHERE u.first_analysis_at IS NULL
      AND c.analysis_n > c.refund_n
      AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.user_id = u.id)
      AND NOT EXISTS (SELECT 1 FROM analysis_jobs j WHERE j.user_id = u.id AND j.status = 'completed')
    ORDER BY c.first_analysis
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="一覧の内容で first_analysis_at を書き込む")
    args = ap.parse_args()

    # `railway run --service <DBのサービス名>` で動かすと、手元から繋がる接続先は
    # DATABASE_PUBLIC_URL に入る(DATABASE_URL は Railway の内部用で、手元からは繋がらない)
    url = os.environ.get("DATABASE_PUBLIC_URL") or os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_PUBLIC_URL も DATABASE_URL も未設定です")
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    engine = create_engine(url)
    print(f"接続先: {engine.url.host}")
    with engine.connect() as conn:
        rows = conn.execute(text(CANDIDATES_SQL)).mappings().all()
        if not rows:
            print("対象者はいません")
            return
        print("メール | 登録日 | analysis の最古 | analysis 件数 | refund 件数")
        for r in rows:
            print(
                f"{r['email']} | {r['created_at']:%Y-%m-%d} | {r['first_analysis']:%Y-%m-%d %H:%M} | "
                f"{r['analysis_n']} | {r['refund_n']}"
            )
        print(f"対象: {len(rows)} 人")
        if not args.apply:
            print("書き込みはしていません。この内容でよければ --apply を付けて実行してください。")
            return
        for r in rows:
            conn.execute(
                text("UPDATE users SET first_analysis_at = :t WHERE id = :id AND first_analysis_at IS NULL"),
                {"t": r["first_analysis"], "id": r["id"]},
            )
        conn.commit()
        print(f"{len(rows)} 人の first_analysis_at を埋めました")


if __name__ == "__main__":
    main()
