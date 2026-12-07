"""Pydantic schemas"""

from datetime import datetime, timezone
from typing import Annotated, Optional, List, Any
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, EmailStr


def _ensure_utc(v: datetime) -> datetime:
    """naive datetime（DB から返る UTC 値）に UTC タイムゾーンを付与する。"""
    if isinstance(v, datetime) and v.tzinfo is None:
        return v.replace(tzinfo=timezone.utc)
    return v


# DB の naive datetime を UTC-aware に変換するアノテーション型
UTCDatetime = Annotated[datetime, BeforeValidator(_ensure_utc)]


# ---- Auth ----

class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str
    icf_level: str = "none"
    referral_code: Optional[str] = None


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class ActivePass(BaseModel):
    """いま使える期間パス"""
    product: str
    ends_at: UTCDatetime
    days_left: int
    analysis_limit: int
    analysis_used: int
    analysis_remaining: int


class UserResponse(BaseModel):
    id: UUID
    name: str
    email: str
    icf_level: str
    credits: int
    is_admin: bool
    role: str = "user"
    mentor_status: str = "none"
    referral_code: Optional[str]
    created_at: UTCDatetime
    # 初めて分析が完了した時刻。null = 未分析
    first_analysis_at: Optional[UTCDatetime] = None
    # ご案内メール(未分析者へのリマインドなど)を受け取る設定か
    guide_emails: bool = True
    # いま使える期間パス。無ければ null
    active_pass: Optional[ActivePass] = None
    # ログイン方法(設計書② P3)
    has_password: bool = True
    login_methods: List[str] = []
    google_email: Optional[str] = None

    class Config:
        from_attributes = True


class AdminUserResponse(BaseModel):
    id: UUID
    name: str
    email: str
    icf_level: str
    credits: int
    is_admin: bool
    created_at: UTCDatetime
    analysis_count: int = 0

    class Config:
        from_attributes = True


class UpdateProfileRequest(BaseModel):
    name: Optional[str] = None
    icf_level: Optional[str] = None
    # ご案内メールを受け取るか(false で配信停止)
    guide_emails: Optional[bool] = None


class UpdateCreditsRequest(BaseModel):
    amount: int
    reason: str = "bonus"


# ---- Sessions ----

class SessionResponse(BaseModel):
    id: UUID
    duration_seconds: float
    coach_ratio: float
    avg_score: float
    scores: Optional[Any]
    # NULL = メタデータ導入前の旧分析（フロントで standard / v2.0 に正規化）
    evaluation_mode: Optional[str] = None
    engine_version: Optional[str] = None
    has_transcript: bool = False  # 逐語録DL可否（本文は返さない）
    created_at: UTCDatetime

    class Config:
        from_attributes = True


# ---- Feedback ----

class FeedbackRequest(BaseModel):
    satisfaction: int
    accuracy: int
    comment: Optional[str] = None


class AdminFeedbackResponse(BaseModel):
    id: UUID
    session_id: UUID
    user_name: str
    user_email: str
    satisfaction: int
    accuracy: int
    comment: Optional[str]
    created_at: UTCDatetime


# ---- Credits ----

class CreditResponse(BaseModel):
    id: UUID
    amount: int
    reason: str
    created_at: UTCDatetime

    class Config:
        from_attributes = True


# ---- Analyze ----

class AnalyzeResponse(BaseModel):
    session_id: UUID
    avg_score: float


class JobAcceptedResponse(BaseModel):
    job_id: UUID


class JobStatusResponse(BaseModel):
    job_id: UUID
    status: str  # pending | processing | completed | failed
    stage: Optional[str] = None  # converting | transcribing | analyzing | reporting
    session_id: Optional[UUID] = None
    error_message: Optional[str] = None


class ActiveJob(BaseModel):
    job_id: UUID
    status: str
    stage: Optional[str] = None
    analysis_tier: Optional[str] = None
    original_filename: Optional[str] = None
    created_at: UTCDatetime
    error_message: Optional[str] = None
    refunded: bool = False
    session_id: Optional[UUID] = None
    reported: bool = False


class ActiveJobResponse(BaseModel):
    # 処理中、または閉じていない直近の失敗。無ければ null
    job: Optional[ActiveJob] = None
    # 完了・失敗メールを送る設定か(画面の「メールでお知らせします」の出し分け用)
    email_notifications: bool = False


class UploadAttemptCreateRequest(BaseModel):
    file_ext: Optional[str] = None
    file_size_bytes: Optional[int] = None
    analysis_tier: Optional[str] = None


class UploadAttemptUpdateRequest(BaseModel):
    status: str  # 画面から報告できるのは 'failed' だけ
    error_detail: Optional[str] = None


class UploadAttemptResponse(BaseModel):
    attempt_id: UUID
    status: str
    job_id: Optional[UUID] = None


# ---- Trends ----

class TrendDataPoint(BaseModel):
    date: str
    analysis_count: int
    avg_score: Optional[float]
    avg_satisfaction: Optional[float]
    avg_accuracy: Optional[float]


# ---- Notices ----

class NoticeResponse(BaseModel):
    id: UUID
    title: str
    body: str
    published_at: Optional[UTCDatetime]
    is_published: bool
    created_at: UTCDatetime

    class Config:
        from_attributes = True


class NoticeCreateRequest(BaseModel):
    title: str
    body: str
    published_at: Optional[datetime] = None
    is_published: bool = False


class NoticeUpdateRequest(BaseModel):
    title: Optional[str] = None
    body: Optional[str] = None
    published_at: Optional[datetime] = None
    is_published: Optional[bool] = None


# ---- Coupons ----

class CouponResponse(BaseModel):
    id: UUID
    code: str
    discount_amount: int
    expires_at: UTCDatetime
    used_at: Optional[UTCDatetime]
    created_at: UTCDatetime

    class Config:
        from_attributes = True


class FeedbackSubmitResponse(BaseModel):
    success: bool = True
    coupon: Optional[CouponResponse] = None


# ---- Mentors ----

class MentorApplyRequest(BaseModel):
    display_name: str
    credential: str  # PCC / MCC
    coaching_years: int
    bio: str
    photo_url: Optional[str] = None
    specialties: List[str]
    client_type: str  # individual / corporate / both
    style_note: Optional[str] = None
    session_duration_minutes: Optional[int] = None
    session_price_jpy: Optional[int] = None
    contact_url: str
    sns_url: Optional[str] = None


class MentorUpdateRequest(BaseModel):
    display_name: Optional[str] = None
    credential: Optional[str] = None
    coaching_years: Optional[int] = None
    bio: Optional[str] = None
    photo_url: Optional[str] = None
    specialties: Optional[List[str]] = None
    client_type: Optional[str] = None
    style_note: Optional[str] = None
    session_duration_minutes: Optional[int] = None
    session_price_jpy: Optional[int] = None
    contact_url: Optional[str] = None
    sns_url: Optional[str] = None


class MentorResponse(BaseModel):
    id: UUID
    user_id: UUID
    display_name: str
    credential: str
    coaching_years: int
    bio: str
    photo_url: Optional[str]
    specialties: List[str]
    client_type: str
    style_note: Optional[str]
    session_duration_minutes: Optional[int]
    session_price_jpy: Optional[int]
    contact_url: str
    sns_url: Optional[str]
    is_active: bool
    view_count: int
    click_count: int
    created_at: UTCDatetime
    updated_at: UTCDatetime

    class Config:
        from_attributes = True


class AdminMentorResponse(BaseModel):
    id: UUID
    user_id: UUID
    user_name: str
    user_email: str
    display_name: str
    credential: str
    coaching_years: int
    bio: str
    photo_url: Optional[str]
    specialties: List[str]
    client_type: str
    contact_url: str
    is_active: bool
    mentor_status: str
    created_at: UTCDatetime


# ---- Password Reset ----

class ForgotPasswordRequest(BaseModel):
    email: str


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str


# ---- Purchases (admin) ----

class AdminPurchaseResponse(BaseModel):
    id: UUID
    user_name: str
    user_email: str
    credits: int
    # 実支払額(クーポン適用後)。記録を始める前の購入は null
    amount_jpy: Optional[int] = None
    created_at: UTCDatetime


# ---- Generic ----

class SuccessResponse(BaseModel):
    success: bool = True


# ---- 既存の未分析者への再案内メール(E1・E2。管理者用) ----

class ReactivationRequest(BaseModel):
    # true(既定)では送らず、宛先の一覧だけを返す
    dry_run: bool = True
    # 1回の実行で送る上限
    limit: int = 100
    # この日時より前に登録した人が対象。省略時は REMINDER_SIGNUP_SINCE(未設定なら現在時刻)
    registered_before: Optional[datetime] = None


class ReactivationUser(BaseModel):
    user_id: str
    email: str
    name: str
    registered_at: UTCDatetime
    credits: int
    kind: Optional[str] = None     # reactivation_untried / reactivation_failed
    label: Optional[str] = None    # E1 / E2
    # お詫びの1クレジット(E2 のときだけ): 付与する(保有0。送信時に付与) / 付与済み / 対象外(保有1以上)
    apology_credit: Optional[str] = None
    reason: Optional[str] = None   # 対象から外した理由(excluded のときだけ)


class ReactivationResponse(BaseModel):
    dry_run: bool
    registered_before: UTCDatetime
    targets: List[ReactivationUser]
    excluded: List[ReactivationUser]
    sent: dict = {}
    failed: int = 0


# ---- Googleログイン(設計書②) ----

class GoogleTicketRequest(BaseModel):
    ticket: str


class GoogleTicketInfoRequest(BaseModel):
    ticket: str
    purpose: str  # 'signup' / 'link_confirm'


class GoogleTicketInfoResponse(BaseModel):
    email: str
    name: Optional[str] = None
    referral_code: Optional[str] = None


class GoogleCompleteSignupRequest(BaseModel):
    ticket: str
    name: str
    icf_level: str = "none"
    agreed: bool = False
    referral_code: Optional[str] = None


class GoogleConfirmLinkRequest(BaseModel):
    ticket: str
    password: str


class GoogleLinkIntentResponse(BaseModel):
    intent: str
