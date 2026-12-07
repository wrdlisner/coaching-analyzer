"""SQLAlchemy models"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column, String, Integer, BigInteger, Float, Text, LargeBinary,
    DateTime, ForeignKey, Enum as SAEnum, Boolean, UniqueConstraint, Index, text
)
from sqlalchemy.dialects.postgresql import UUID, JSON, ARRAY
from sqlalchemy.orm import relationship

from database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(255), nullable=False)
    email = Column(String(255), unique=True, nullable=False, index=True)
    # NULL = パスワード未設定(Googleログインのみのユーザー)
    password_hash = Column(String(255), nullable=True)
    icf_level = Column(
        SAEnum("acc", "pcc", "mcc", "none", name="icf_level_enum"),
        nullable=False,
        default="none"
    )
    credits = Column(Integer, nullable=False, default=0)
    is_admin = Column(Boolean, nullable=False, default=False)
    role = Column(String(20), nullable=False, default="user")
    mentor_status = Column(String(20), nullable=False, default="none")
    referral_code = Column(String(20), unique=True, nullable=True, index=True)
    referred_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    # メールアドレスの受信箱を本人が持っていると確認できた時刻
    # (パスワード再設定の完了、またはGoogleでの確認済みメール一致で記録する)
    email_verified_at = Column(DateTime, nullable=True)
    signup_method = Column(String(16), nullable=False, default="password")  # password / google
    # 初めて分析が完了した時刻。「未分析かどうか」はこの列で判定する
    # (sessions は180日で削除されるため、行の有無では判定できない)
    first_analysis_at = Column(DateTime, nullable=True)
    # ご案内メール(未分析者へのリマインドなど)の配信を停止した時刻。NULL = 受け取る。
    # 分析の完了・失敗メール、パスワード再設定などの通知には影響させない
    email_optout_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    sessions = relationship("Session", back_populates="user")
    credit_records = relationship("Credit", back_populates="user")
    notice_reads = relationship("NoticeRead", back_populates="user")
    coupons = relationship("Coupon", back_populates="user")
    mentor_profile = relationship("Mentor", back_populates="user", uselist=False)
    identities = relationship("UserIdentity", back_populates="user", cascade="all, delete-orphan")
    passes = relationship("Pass", back_populates="user", order_by="Pass.ends_at")

    @property
    def active_pass(self):
        """いま使える期間パス(複数あれば終了が早いもの)の要約。無ければ None"""
        now = datetime.now(timezone.utc)
        for p in self.passes:
            if p.is_active(now):
                return p.summary(now)
        return None

    @property
    def guide_emails(self) -> bool:
        """ご案内メールを受け取る設定か"""
        return self.email_optout_at is None

    @property
    def has_password(self) -> bool:
        return bool(self.password_hash)

    @property
    def google_email(self):
        for identity in self.identities:
            if identity.provider == "google":
                return identity.email
        return None

    @property
    def login_methods(self) -> list:
        methods = ["password"] if self.password_hash else []
        methods += sorted({identity.provider for identity in self.identities})
        return methods


class Session(Base):
    __tablename__ = "sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    duration_seconds = Column(Float, nullable=False, default=0.0)
    coach_ratio = Column(Float, nullable=False, default=0.0)
    avg_score = Column(Float, nullable=False, default=0.0)
    scores = Column(JSON, nullable=True)
    pdf_data = Column(LargeBinary, nullable=True)
    # 評価メタデータ（NULL = メタデータ導入前の旧分析。表示層で standard / v2.0 に正規化）
    evaluation_mode = Column(String(16), nullable=True)   # 'standard' | 'acc'
    engine_version = Column(String(16), nullable=True)    # '2.1' 等
    # 逐語録（transcriberのutterancesそのまま）。行削除（180日）と共に消える
    transcript_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    expires_at = Column(DateTime, nullable=True)

    user = relationship("User", back_populates="sessions")
    feedbacks = relationship("Feedback", back_populates="session", cascade="all, delete-orphan")

    @property
    def has_transcript(self) -> bool:
        return self.transcript_json is not None


class Credit(Base):
    """クレジットの増減の記録。

    reason: analysis(分析で消費) / feedback / bonus(登録特典・管理者の手動付与) / referral(紹介) /
            purchase(購入) / refund(分析エラーの返却) / apology(お詫びの付与。E2 の再案内で1人1回)
    enum に値を足すときは、main.py の _run_migrations() に ALTER TYPE を必ず足す。
    """
    __tablename__ = "credits"
    __table_args__ = (
        # お詫びの付与は1人1回(再案内の送信をやり直しても二重に付かないようにする)
        Index(
            "uq_credits_apology_user", "user_id", unique=True,
            postgresql_where=text("reason = 'apology'"),
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    amount = Column(Integer, nullable=False)
    reason = Column(
        SAEnum(
            "analysis", "feedback", "bonus", "referral", "purchase", "refund", "apology",
            name="credit_reason_enum",
        ),
        nullable=False
    )
    # 購入時の実支払額(Stripe の amount_total。クーポン適用後)。購入以外の行と、
    # この列の導入前の購入は NULL(売上の集計では改定前の定価で推定する)
    amount_jpy = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    user = relationship("User", back_populates="credit_records")


class Feedback(Base):
    __tablename__ = "feedbacks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(UUID(as_uuid=True), ForeignKey("sessions.id"), nullable=False)
    satisfaction = Column(Integer, nullable=False)
    accuracy = Column(Integer, nullable=False)
    comment = Column(Text, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    session = relationship("Session", back_populates="feedbacks")


class Notice(Base):
    __tablename__ = "notices"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(255), nullable=False)
    body = Column(Text, nullable=False)
    published_at = Column(DateTime, nullable=True)
    is_published = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    reads = relationship("NoticeRead", back_populates="notice")


class AnalysisJob(Base):
    __tablename__ = "analysis_jobs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    status = Column(
        SAEnum("pending", "processing", "completed", "failed", name="job_status_enum"),
        nullable=False,
        default="pending",
    )
    session_id = Column(UUID(as_uuid=True), ForeignKey("sessions.id", ondelete="SET NULL"), nullable=True)
    error_message = Column(Text, nullable=True)
    # 'standard' / 'deep'。NULL = この列の導入前のジョブ(standard 扱い)
    analysis_tier = Column(String(16), nullable=True)
    # 処理中の段階: converting / transcribing / analyzing / reporting
    stage = Column(String(16), nullable=True)
    original_filename = Column(String(255), nullable=True)  # 画面・メールでの表示用
    file_size_bytes = Column(BigInteger, nullable=True)
    notified_at = Column(DateTime, nullable=True)    # 完了・失敗メールを送った時刻(二重送信の防止)
    dismissed_at = Column(DateTime, nullable=True)   # 利用者が失敗の表示を閉じた時刻
    reported_at = Column(DateTime, nullable=True)    # 利用者が「不具合を報告」を押した時刻
    # 失敗時に戻した数(クレジット払いは返却したクレジット数、パス払いはパスに戻した回数分)。
    # NULL = この列の導入前のジョブ(error_message が文言として完結している)
    refunded_credits = Column(Integer, nullable=True)
    # 何で払ったか: 'credit' / 'pass'。NULL = この列の導入前のジョブ(credit 扱い)
    paid_with = Column(String(16), nullable=True)
    # パスで払った場合の passes.id
    pass_id = Column(UUID(as_uuid=True), ForeignKey("passes.id"), nullable=True)
    # 消費した回数(通常1、ディープ2)。NULL = この列の導入前のジョブ(analysis_tier から決める)
    cost_units = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


def _as_utc(value: datetime) -> datetime:
    """DBから読んだ時刻(タイムゾーン無しのUTC)を、タイムゾーン付きのUTCにそろえる"""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class Pass(Base):
    """期間パス(一定期間、上限回数まで分析できる)。購入1回につき1行。

    有効 = starts_at <= now < ends_at かつ analysis_used < analysis_limit。
    analysis_used には、通常分析で1、ディープ分析で2を足す(分析が失敗したら戻す)。
    """
    __tablename__ = "passes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    product = Column(String(32), nullable=False)             # 'icf_exam_90d'
    starts_at = Column(DateTime, nullable=False)             # 購入確定時
    ends_at = Column(DateTime, nullable=False)               # 開始 + 有効日数
    analysis_limit = Column(Integer, nullable=False)         # 購入時点の上限(回数分)
    analysis_used = Column(Integer, nullable=False, default=0, server_default="0")
    price_paid_jpy = Column(Integer, nullable=True)          # Stripe の amount_total
    checkout_session_id = Column(String(255), unique=True, nullable=False)  # 二重作成の防止
    expiry_notified_at = Column(DateTime, nullable=True)     # 期限前メールを送った時刻
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    user = relationship("User", back_populates="passes")

    @property
    def analysis_remaining(self) -> int:
        return max(0, self.analysis_limit - (self.analysis_used or 0))

    def is_active(self, now: datetime) -> bool:
        return _as_utc(self.starts_at) <= now < _as_utc(self.ends_at) and self.analysis_remaining > 0

    def days_left(self, now: datetime) -> int:
        """残り日数(端数は切り上げ。最終日は1)"""
        seconds = (_as_utc(self.ends_at) - now).total_seconds()
        return max(0, -(-int(seconds) // 86400))

    def summary(self, now: datetime) -> dict:
        return {
            "product": self.product,
            "ends_at": self.ends_at,
            "days_left": self.days_left(now),
            "analysis_limit": self.analysis_limit,
            "analysis_used": self.analysis_used or 0,
            "analysis_remaining": self.analysis_remaining,
        }


class EmailLog(Base):
    """ご案内メールの送信記録。同じ人に同じ種別を2回送らないための台帳。

    kind: first_analysis_d1 / first_analysis_d3 / reactivation_untried / reactivation_failed
    送る前に行を入れ(一意制約で二重送信を防ぐ)、送信に失敗したら行を消す。
    """
    __tablename__ = "email_log"
    __table_args__ = (UniqueConstraint("user_id", "kind", name="uq_email_log_user_kind"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    kind = Column(String(40), nullable=False)
    sent_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))


class UploadAttempt(Base):
    """アップロードの試行(計測用)。

    サーバーに届く前に切れたアップロードは analysis_jobs に残らないため、
    画面がアップロードを始める前に1行作り、結果を後から書き込む。
    """
    __tablename__ = "upload_attempts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    file_ext = Column(String(8), nullable=True)
    file_size_bytes = Column(BigInteger, nullable=True)
    analysis_tier = Column(String(16), nullable=True)
    # started → accepted(ジョブ作成) / failed(画面がエラーを受け取った) / abandoned(60分たっても started のまま)
    status = Column(String(16), nullable=False, default="started")
    error_detail = Column(String(500), nullable=True)  # 画面が受け取ったエラー(HTTPステータスと文言)
    job_id = Column(UUID(as_uuid=True), nullable=True)  # 受付できた場合の analysis_jobs.id
    reported_at = Column(DateTime, nullable=True)       # 利用者が「不具合を報告」を押した時刻
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class NoticeRead(Base):
    __tablename__ = "notice_reads"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    notice_id = Column(UUID(as_uuid=True), ForeignKey("notices.id"), nullable=False)
    read_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    user = relationship("User", back_populates="notice_reads")
    notice = relationship("Notice", back_populates="reads")


class Coupon(Base):
    __tablename__ = "coupons"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    code = Column(String(20), unique=True, nullable=False, index=True)
    discount_amount = Column(Integer, nullable=False)  # ¥100 / 200 / 300
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    reserved_until = Column(DateTime, nullable=True)  # 決済処理中の予約（多重利用防止）
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    user = relationship("User", back_populates="coupons")


class StripeEvent(Base):
    """処理済みStripe WebhookイベントID（再送による二重クレジット付与を防ぐ）"""
    __tablename__ = "stripe_events"

    id = Column(String(255), primary_key=True)  # Stripe イベントID（evt_xxx）
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    token = Column(String(64), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class UserInsight(Base):
    """AI生成のユーザーインサイト。

    kind='profile':    ユーザーにつき1行をUPSERT（「AIから見たあなた」+タイプ診断）
    kind='semiannual': (user_id, period_label) につき1行、生成後は不変（半期成長レポート）
    """
    __tablename__ = "user_insights"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    kind = Column(String(20), nullable=False)           # 'profile' | 'semiannual'
    period_label = Column(String(10), nullable=True)    # semiannualのみ '2026-H1' 等
    payload = Column(JSON, nullable=False)
    engine_version = Column(String(16), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class Mentor(Base):
    __tablename__ = "mentors"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, unique=True)

    display_name = Column(String(255), nullable=False)
    credential = Column(String(10), nullable=False)  # PCC / MCC
    coaching_years = Column(Integer, nullable=False)
    bio = Column(Text, nullable=False)
    photo_url = Column(Text, nullable=True)

    specialties = Column(ARRAY(String), nullable=False, default=[])
    client_type = Column(String(20), nullable=False)  # individual / corporate / both
    style_note = Column(Text, nullable=True)

    session_duration_minutes = Column(Integer, nullable=True)   # 例: 60
    session_price_jpy = Column(Integer, nullable=True)          # 例: 10000

    contact_url = Column(Text, nullable=False)
    sns_url = Column(Text, nullable=True)

    is_active = Column(Boolean, nullable=False, default=True)
    view_count = Column(Integer, nullable=False, default=0)
    click_count = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    user = relationship("User", back_populates="mentor_profile")


class UserIdentity(Base):
    """外部ログイン(Googleなど)の連携。1ユーザーにつき1プロバイダー1件"""
    __tablename__ = "user_identities"
    __table_args__ = (
        UniqueConstraint("provider", "provider_subject", name="uq_user_identities_provider_subject"),
        UniqueConstraint("user_id", "provider", name="uq_user_identities_user_provider"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String(16), nullable=False)            # 'google'(将来 'kakao', 'line')
    provider_subject = Column(String(255), nullable=False)   # Googleの sub(不変ID)
    email = Column(String(255), nullable=True)               # 連携時点のプロバイダー側メール(表示用)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    last_login_at = Column(DateTime, nullable=True)

    user = relationship("User", back_populates="identities")


class AuthTicket(Base):
    """OAuthコールバック後にフロントへ渡す使い捨てチケット(PasswordResetTokenと同じ作り)"""
    __tablename__ = "auth_tickets"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_hash = Column(String(64), unique=True, nullable=False, index=True)  # sha256
    purpose = Column(String(16), nullable=False)    # 'login' / 'signup' / 'link_confirm'
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    payload = Column(JSON, nullable=True)           # signup / link_confirm: sub, email, name, ref
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
