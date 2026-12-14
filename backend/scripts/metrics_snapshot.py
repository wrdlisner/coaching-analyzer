"""
coachmark 週次メトリクス・スナップショット（読み取り専用）

使い方:
  cd backend
  DATABASE_URL=postgresql://... python scripts/metrics_snapshot.py            # 標準出力にMarkdown
  DATABASE_URL=... STRIPE_SECRET_KEY=sk_live_... python scripts/metrics_snapshot.py --out ../metrics.md

  --out を付けると、metrics.md の先頭(## 最新スナップショット の直下)に今回分を挿入する。
  STRIPE_SECRET_KEY があれば売上は Stripe の実績(成功した決済の合計)、
  なければ DB の記録から出す。credits.amount_jpy(実支払額。クーポン適用後)がある購入はその値、
  NULL の購入(記録を始める前=価格改定前)だけ改定前の定価表で推定する。
  90日パスの売上(passes.price_paid_jpy)は、DBの記録から出す月売上に合算する。

書き込みは一切しない。読み取り専用ロールで接続すること(README参照)。
"""

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, text

# 改定前の定価(credits -> yen)。credits.amount_jpy が NULL の購入にだけ使う。
# 価格を変えてもこの表は変えない(過去月の売上が動いてしまうため)。pricing.PACK_PRICES_BEFORE_REVISION と同じ値
LEGACY_PACK_PRICE = {1: 500, 3: 1200, 10: 3500}


def q(conn, sql, **params):
    return conn.execute(text(sql), params).mappings().all()


def one(conn, sql, **params):
    row = conn.execute(text(sql), params).first()
    return row[0] if row else None


def stripe_revenue_by_month(months):
    """Stripeの成功決済(JPY)を月別合計。キーが無ければ None。"""
    key = os.environ.get("STRIPE_SECRET_KEY")
    if not key:
        return None
    try:
        import stripe
    except ImportError:
        return None
    stripe.api_key = key
    since = int((datetime.now(timezone.utc) - timedelta(days=31 * months)).timestamp())
    totals = {}
    for pi in stripe.PaymentIntent.list(created={"gte": since}, limit=100).auto_paging_iter():
        if pi.status != "succeeded" or pi.currency != "jpy":
            continue
        ym = datetime.fromtimestamp(pi.created, tz=timezone.utc).strftime("%Y-%m")
        totals[ym] = totals.get(ym, 0) + pi.amount_received
    return totals


def build(conn):
    now = datetime.now(timezone.utc)
    w0 = now - timedelta(days=7)
    w1 = now - timedelta(days=14)
    this_month = now.strftime("%Y-%m")
    last_month = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    two_ago = (now.replace(day=1) - timedelta(days=1)).replace(day=1) - timedelta(days=1)
    two_ago = two_ago.strftime("%Y-%m")

    # --- 登録 ---
    users_total = one(conn, "SELECT count(*) FROM users")
    users_w0 = one(conn, "SELECT count(*) FROM users WHERE created_at >= :t", t=w0)
    users_w1 = one(conn, "SELECT count(*) FROM users WHERE created_at >= :a AND created_at < :b", a=w1, b=w0)
    by_method = q(conn, "SELECT signup_method, count(*) AS n FROM users GROUP BY 1 ORDER BY 2 DESC")
    referred = one(conn, "SELECT count(*) FROM users WHERE referred_by IS NOT NULL")

    # --- 有効化(1回でも分析した人) ---
    # sessions は180日で削除されるため、行の有無ではなく users.first_analysis_at で数える
    activated = one(conn, "SELECT count(*) FROM users WHERE first_analysis_at IS NOT NULL")
    # sessions を数える指標(分析数・継続率)は、残っている直近180日ぶんだけが対象
    sessions_total = one(conn, "SELECT count(*) FROM sessions")
    sessions_w0 = one(conn, "SELECT count(*) FROM sessions WHERE created_at >= :t", t=w0)
    sessions_w1 = one(conn, "SELECT count(*) FROM sessions WHERE created_at >= :a AND created_at < :b", a=w1, b=w0)
    active_users_w0 = one(conn, "SELECT count(DISTINCT user_id) FROM sessions WHERE created_at >= :t", t=w0)

    # --- 有料 ---
    paying_total = one(conn, "SELECT count(DISTINCT user_id) FROM credits WHERE reason='purchase'")
    purchases_w0 = one(conn, "SELECT count(*) FROM credits WHERE reason='purchase' AND created_at >= :t", t=w0)
    new_paying_w0 = one(conn, """
        SELECT count(*) FROM (
          SELECT user_id, min(created_at) AS first_buy FROM credits WHERE reason='purchase' GROUP BY user_id
        ) f WHERE first_buy >= :t""", t=w0)
    repeat_buyers = one(conn, """
        SELECT count(*) FROM (
          SELECT user_id FROM credits WHERE reason='purchase' GROUP BY user_id HAVING count(*) >= 2
        ) r""")
    pack_mix = q(conn, "SELECT amount AS credits, count(*) AS n FROM credits WHERE reason='purchase' GROUP BY 1 ORDER BY 1")
    est_by_month = q(conn, """
        SELECT to_char(created_at, 'YYYY-MM') AS ym, amount, amount_jpy
        FROM credits WHERE reason='purchase' AND created_at >= :t""",
        t=now - timedelta(days=100))
    est = {}
    for r in est_by_month:
        paid = r["amount_jpy"] if r["amount_jpy"] is not None else LEGACY_PACK_PRICE.get(r["amount"], 0)
        est[r["ym"]] = est.get(r["ym"], 0) + paid

    # --- 90日パス ---
    pass_total = one(conn, "SELECT count(*) FROM passes")
    pass_w0 = one(conn, "SELECT count(*) FROM passes WHERE created_at >= :t", t=w0)
    pass_revenue_total = one(conn, "SELECT coalesce(sum(price_paid_jpy), 0) FROM passes")
    pass_revenue_w0 = one(conn, "SELECT coalesce(sum(price_paid_jpy), 0) FROM passes WHERE created_at >= :t", t=w0)
    pass_active = one(conn, """
        SELECT count(*) FROM passes
        WHERE starts_at <= :n AND ends_at > :n AND analysis_used < analysis_limit""", n=now)
    pass_usage = conn.execute(text(
        "SELECT round(avg(analysis_used), 1), max(analysis_used) FROM passes"
    )).first()
    pass_buyers = one(conn, "SELECT count(DISTINCT user_id) FROM passes")
    # クレジット→パス転換: 最初のパスより前に、クレジットを買っていた人
    pass_from_credit = one(conn, """
        SELECT count(*) FROM (
          SELECT user_id, min(created_at) AS first_pass FROM passes GROUP BY user_id
        ) f WHERE EXISTS (
          SELECT 1 FROM credits c
          WHERE c.user_id = f.user_id AND c.reason = 'purchase' AND c.created_at < f.first_pass)""")
    # 期限切れパスの持ち主と、そのうち、あとから別のパスを買った人
    pass_expired_owners = one(conn, "SELECT count(DISTINCT user_id) FROM passes WHERE ends_at <= :n", n=now)
    pass_repurchased = one(conn, """
        SELECT count(DISTINCT p.user_id) FROM passes p
        WHERE p.ends_at <= :n AND EXISTS (
          SELECT 1 FROM passes q WHERE q.user_id = p.user_id AND q.starts_at > p.starts_at)""", n=now)
    pass_by_month = q(conn, """
        SELECT to_char(created_at, 'YYYY-MM') AS ym, coalesce(sum(price_paid_jpy), 0) AS yen
        FROM passes WHERE created_at >= :t GROUP BY 1""",
        t=now - timedelta(days=100))
    # 月売上は「クレジット + パス」の合計で出す
    for r in pass_by_month:
        est[r["ym"]] = est.get(r["ym"], 0) + int(r["yen"])
    actual = stripe_revenue_by_month(3)

    # --- 継続(分析ベース): 先月分析した人のうち今月も分析した割合 ---
    ret = one(conn, """
        WITH m AS (
          SELECT DISTINCT user_id, to_char(created_at, 'YYYY-MM') AS ym FROM sessions
        )
        SELECT CASE WHEN count(a.user_id) = 0 THEN NULL
               ELSE round(100.0 * count(b.user_id) / count(a.user_id), 1) END
        FROM m a LEFT JOIN m b ON a.user_id = b.user_id AND b.ym = :cur
        WHERE a.ym = :prev""", cur=this_month, prev=last_month)
    ret_prev = one(conn, """
        WITH m AS (
          SELECT DISTINCT user_id, to_char(created_at, 'YYYY-MM') AS ym FROM sessions
        )
        SELECT CASE WHEN count(a.user_id) = 0 THEN NULL
               ELSE round(100.0 * count(b.user_id) / count(a.user_id), 1) END
        FROM m a LEFT JOIN m b ON a.user_id = b.user_id AND b.ym = :cur
        WHERE a.ym = :prev""", cur=last_month, prev=two_ago)

    # --- 購入候補: 分析経験ありでクレジット0 ---
    zero_credit_experienced = one(conn, """
        SELECT count(*) FROM users WHERE credits = 0 AND first_analysis_at IS NOT NULL""")
    never_analyzed = one(conn, "SELECT count(*) FROM users WHERE first_analysis_at IS NULL")

    # --- フィードバック ---
    fb = conn.execute(text("""
        SELECT count(*), round(avg(satisfaction),2), round(avg(accuracy),2)
        FROM feedbacks WHERE created_at >= :t"""), {"t": now - timedelta(days=30)}).first()

    def delta(a, b):
        return f"{a} (先週 {b})"

    def yen(n):
        return f"¥{n:,}"

    lines = []
    lines.append(f"### {now.strftime('%Y-%m-%d')} 週次スナップショット")
    lines.append("")
    lines.append("| 指標 | 値 |")
    lines.append("|---|---|")
    lines.append(f"| 登録ユーザー累計 | {users_total} |")
    lines.append(f"| 新規登録(7日) | {delta(users_w0, users_w1)} |")
    lines.append(f"| 登録方法 | " + ", ".join(f"{r['signup_method']}={r['n']}" for r in by_method) + " |")
    lines.append(f"| 紹介経由の登録 | {referred} |")
    lines.append(f"| 分析経験あり(有効化) | {activated} / {users_total} |")
    lines.append(f"| 未分析のまま | {never_analyzed} |")
    lines.append(f"| 分析数 累計(直近180日ぶん) / 7日 | {sessions_total} / {delta(sessions_w0, sessions_w1)} |")
    lines.append(f"| 7日間アクティブ(分析した人) | {active_users_w0} |")
    lines.append(f"| 有料ユーザー累計(購入経験) | {paying_total} |")
    lines.append(f"| 購入件数(7日) / 初購入(7日) | {purchases_w0} / {new_paying_w0} |")
    lines.append(f"| リピート購入者(2回以上) | {repeat_buyers} |")
    lines.append(f"| パック内訳(累計) | " + ", ".join(f"{r['credits']}回={r['n']}件" for r in pack_mix) + " |")
    if actual is not None:
        lines.append(f"| 売上 {this_month}(Stripe実績) | {yen(actual.get(this_month, 0))} |")
        lines.append(f"| 売上 {last_month}(Stripe実績) | {yen(actual.get(last_month, 0))} |")
    else:
        note = "クレジット+パス。DBの記録。実支払額の無い購入は改定前の定価で推定"
        lines.append(f"| 売上 {this_month}({note}) | {yen(est.get(this_month, 0))} |")
        lines.append(f"| 売上 {last_month}({note}) | {yen(est.get(last_month, 0))} |")
    lines.append(f"| パス購入数 累計 / 7日 | {pass_total} / {pass_w0} |")
    lines.append(f"| パス売上 累計 / 7日 | {yen(int(pass_revenue_total))} / {yen(int(pass_revenue_w0))} |")
    lines.append(f"| 有効なパス | {pass_active} |")
    if pass_total:
        lines.append(f"| パス1本あたりの分析回数分 平均 / 最大 | {pass_usage[0]} / {pass_usage[1]} |")
    else:
        lines.append("| パス1本あたりの分析回数分 平均 / 最大 | — |")
    lines.append(f"| パス購入者のうち、先にクレジットを買っていた人 | {pass_from_credit} / {pass_buyers} |")
    lines.append(f"| 期限切れパスの持ち主のうち、再購入した人 | {pass_repurchased} / {pass_expired_owners} |")
    lines.append(f"| 分析継続率 {last_month}→{this_month}(直近180日ぶん) | {ret if ret is not None else '—'}% (前月 {ret_prev if ret_prev is not None else '—'}%) |")
    lines.append(f"| 購入候補(分析経験あり・残クレジット0) | {zero_credit_experienced} |")
    lines.append(f"| フィードバック(30日) 件数/満足/精度 | {fb[0]} / {fb[1]} / {fb[2]} |")
    lines.append("")
    lines.append("目標: 半年後 月売上20万円(2027-04) / 1年後 50万円(2027-10)。")
    lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="metrics.md のパス。指定すると先頭に挿入する")
    args = ap.parse_args()

    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL が未設定です")
    engine = create_engine(url)
    with engine.connect() as conn:
        md = build(conn)

    if not args.out:
        print(md)
        return

    marker = "## 最新スナップショット"
    if os.path.exists(args.out):
        body = open(args.out, encoding="utf-8").read()
    else:
        body = "# coachmark metrics\n\n" + marker + "\n\n"
    if marker not in body:
        body = body.rstrip() + "\n\n" + marker + "\n\n"
    head, tail = body.split(marker, 1)
    new = head + marker + "\n\n" + md + "\n" + tail.lstrip("\n")
    open(args.out, "w", encoding="utf-8").write(new)
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
