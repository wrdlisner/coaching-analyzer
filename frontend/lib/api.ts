import type { PackKey } from './offers'

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'

// ---- Token management ----

export function getToken(): string | null {
  if (typeof window === 'undefined') return null
  return localStorage.getItem('token')
}

export function setToken(token: string): void {
  localStorage.setItem('token', token)
}

export function removeToken(): void {
  localStorage.removeItem('token')
}

// ---- Base request ----

export async function apiRequest<T>(
  method: string,
  path: string,
  body?: unknown,
  isForm?: boolean,
): Promise<T> {
  const token = getToken()
  const headers: Record<string, string> = {}

  if (token) {
    headers['Authorization'] = `Bearer ${token}`
  }

  let fetchBody: BodyInit | undefined
  if (body && isForm) {
    fetchBody = body as FormData
  } else if (body) {
    headers['Content-Type'] = 'application/json'
    fetchBody = JSON.stringify(body)
  }

  let res: Response
  try {
    res = await fetch(`${API_URL}${path}`, {
      method,
      headers,
      body: fetchBody,
    })
  } catch {
    throw new Error('サーバーに接続できませんでした。時間をおいて再度お試しください。')
  }

  if (res.status === 401) {
    removeToken()
    window.location.href = '/login'
    throw new Error('Unauthorized')
  }

  if (!res.ok) {
    let errorDetail = `HTTP ${res.status}`
    try {
      const errJson = await res.json()
      errorDetail = errJson.detail || errorDetail
    } catch {
      // ignore
    }
    throw new Error(errorDetail)
  }

  return res.json() as Promise<T>
}

// バイナリ（docx / PDF）ダウンロード用。エラーハンドリングは apiRequest と同方針
export async function apiRequestBlob(path: string): Promise<Blob> {
  const token = getToken()
  const headers: Record<string, string> = {}
  if (token) headers['Authorization'] = `Bearer ${token}`

  let res: Response
  try {
    res = await fetch(`${API_URL}${path}`, { method: 'GET', headers })
  } catch {
    throw new Error('サーバーに接続できませんでした。時間をおいて再度お試しください。')
  }

  if (res.status === 401) {
    removeToken()
    window.location.href = '/login'
    throw new Error('Unauthorized')
  }

  if (!res.ok) {
    let errorDetail = `HTTP ${res.status}`
    try {
      const errJson = await res.json()
      errorDetail = errJson.detail || errorDetail
    } catch {
      // ignore
    }
    throw new Error(errorDetail)
  }

  return res.blob()
}

// ---- Auth ----

// いま使える期間パス(90日パス)
export interface ActivePass {
  product: string
  ends_at: string
  days_left: number
  analysis_limit: number
  analysis_used: number
  analysis_remaining: number
}

export interface UserInfo {
  id: string
  name: string
  email: string
  icf_level: string
  credits: number
  is_admin: boolean
  role: string
  mentor_status: string
  referral_code: string | null
  created_at: string
  // 管理者用の一覧(/api/admin/users)でだけ返る。/api/auth/me には含まれないので、
  // 「分析したことがあるか」の判定には first_analysis_at を使うこと
  analysis_count: number
  // 初めて分析が完了した時刻。null = 未分析
  first_analysis_at?: string | null
  // ご案内メール(未分析の方へのご案内など)を受け取る設定か。項目が無い応答は「受け取る」扱い
  guide_emails?: boolean
  // いま使える期間パス。無ければ null(項目が無い応答も「無し」扱い)
  active_pass?: ActivePass | null
  // ログイン方法(設計書② P3)
  has_password?: boolean
  login_methods?: string[]
  google_email?: string | null
}

export interface TokenResponse {
  access_token: string
  token_type: string
}

export const auth = {
  async register(data: {
    name: string
    email: string
    password: string
    icf_level: string
    referral_code?: string | null
  }): Promise<TokenResponse> {
    return apiRequest('POST', '/api/auth/register', data)
  },

  async login(data: { email: string; password: string }): Promise<TokenResponse> {
    return apiRequest('POST', '/api/auth/login', data)
  },

  async getMe(): Promise<UserInfo> {
    return apiRequest('GET', '/api/auth/me')
  },

  async updateProfile(data: { name?: string; icf_level?: string; guide_emails?: boolean }): Promise<UserInfo> {
    return apiRequest('PATCH', '/api/auth/me', data)
  },

  async forgotPassword(email: string): Promise<{ success: boolean }> {
    return apiRequest('POST', '/api/auth/forgot-password', { email })
  },

  async resetPassword(token: string, new_password: string): Promise<{ success: boolean }> {
    return apiRequest('POST', '/api/auth/reset-password', { token, new_password })
  },
}

// ---- ご案内メールの配信停止(ログイン不要。メールのリンクから開く) ----

export const emailPrefs = {
  // u: ユーザーID、sig: リンクの署名(どちらもメールのリンクに付いている値)
  async unsubscribe(u: string, sig: string): Promise<{ success: boolean }> {
    return apiRequest('POST', '/api/email/unsubscribe', { u, sig })
  },
}

// ---- Googleログイン(設計書②) ----

// Google Cloud 側の設定と本番確認が済むまでボタンを出さないためのスイッチ
export const GOOGLE_LOGIN_ENABLED = process.env.NEXT_PUBLIC_GOOGLE_LOGIN_ENABLED === 'true'

export function googleStartUrl(referralCode?: string | null): string {
  const query = referralCode ? `?ref=${encodeURIComponent(referralCode)}` : ''
  return `${API_URL}/api/auth/google/start${query}`
}

// アカウント設定から連携を始めるURL(intent は link-intent で受け取る)
export function googleLinkUrl(intent: string): string {
  return `${API_URL}/api/auth/google/start?intent=${encodeURIComponent(intent)}`
}

// コールバック後のURLフラグメント(#ticket=...)からチケットを取り出し、履歴から消す
export function takeTicketFromHash(): string | null {
  if (typeof window === 'undefined') return null
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ''))
  const ticket = params.get('ticket')
  if (ticket) {
    window.history.replaceState(null, '', window.location.pathname + window.location.search)
  }
  return ticket
}

export interface GoogleTicketInfo {
  email: string
  name: string | null
  referral_code: string | null
}

export const googleAuth = {
  async exchange(ticket: string): Promise<TokenResponse> {
    return apiRequest('POST', '/api/auth/google/exchange', { ticket })
  },

  async ticketInfo(ticket: string, purpose: 'signup' | 'link_confirm'): Promise<GoogleTicketInfo> {
    return apiRequest('POST', '/api/auth/google/ticket-info', { ticket, purpose })
  },

  async completeSignup(data: {
    ticket: string
    name: string
    icf_level: string
    agreed: boolean
    referral_code?: string | null
  }): Promise<TokenResponse> {
    return apiRequest('POST', '/api/auth/google/complete-signup', data)
  },

  async confirmLink(ticket: string, password: string): Promise<TokenResponse> {
    return apiRequest('POST', '/api/auth/google/confirm-link', { ticket, password })
  },

  async linkIntent(): Promise<{ intent: string }> {
    return apiRequest('POST', '/api/auth/google/link-intent')
  },

  async unlink(): Promise<{ success: boolean }> {
    return apiRequest('DELETE', '/api/auth/google/link')
  },
}

// ---- Sessions ----

export interface SessionSummary {
  id: string
  duration_seconds: number
  coach_ratio: number
  avg_score: number
  scores: {
    analysis_tier?: 'standard' | 'deep'
    competencies: Array<{ id: number; name: string; score: number }>
    overall_summary?: string
    qualification_comment?: string
    strengths_improvements?: {
      strengths: string[]
      improvements: string[]
      overall_comment: string
    }
    deep_dive?: {
      core_patterns?: string
      focus_theme?: { title?: string; detail?: string }
      practice_steps?: string[]
    } | null
    diff_comment?: {
      text: string | null
      prev_session_id: string
      prev_created_at: string
    } | null
  } | null
  // null = メタデータ導入前の旧分析（normalizeEngineで standard / v2.0 に正規化）
  evaluation_mode: string | null
  engine_version: string | null
  has_transcript: boolean
  created_at: string
}

export const sessions = {
  async list(): Promise<SessionSummary[]> {
    return apiRequest('GET', '/api/sessions')
  },

  async get(id: string): Promise<SessionSummary> {
    return apiRequest('GET', `/api/sessions/${id}`)
  },

  async downloadTranscript(id: string): Promise<Blob> {
    return apiRequestBlob(`/api/sessions/${id}/transcript.docx`)
  },
}

// ---- Insights（AIコメント・タイプ診断・半期レポート） ----

export interface ProfileInsightPayload {
  strengths: string
  improvement_theme: string
  tagline: string
  archetype: { id: string; label: string } | null
  recurring: { theme: string; count: number } | null
  source_session_count: number
}

export interface ProfileInsightResponse {
  payload: ProfileInsightPayload | null
  engine_version: string | null
  updated_at: string | null
}

export interface SemiannualPayload {
  highlights: string
  improved_competencies: Array<{ id: number; name: string; comment: string }>
  ongoing_challenges: string
  next_focus: string[]
  session_count: number
  avg_score_start: number | null
  avg_score_end: number | null
}

export interface SemiannualReport {
  period_label: string
  payload: SemiannualPayload
  created_at: string
}

export interface SemiannualListResponse {
  reports: SemiannualReport[]
  generatable_period: string | null
}

export const insights = {
  async getMe(): Promise<ProfileInsightResponse> {
    return apiRequest('GET', '/api/insights/me')
  },

  async listSemiannual(): Promise<SemiannualListResponse> {
    return apiRequest('GET', '/api/insights/semiannual')
  },

  async generateSemiannual(period: string): Promise<SemiannualReport> {
    return apiRequest('POST', `/api/insights/semiannual/${period}/generate`)
  },
}

export const meta = {
  async getEngine(): Promise<{ engine_version: string; evaluation_modes: Record<string, string> }> {
    return apiRequest('GET', '/api/meta/engine')
  },
}

export const reports = {
  async downloadGrowthPdf(): Promise<Blob> {
    return apiRequestBlob('/api/reports/growth.pdf')
  },
}

// ---- Analyze ----

export interface JobAcceptedResponse {
  job_id: string
}

export type JobStatus = 'pending' | 'processing' | 'completed' | 'failed'
export type JobStage = 'converting' | 'transcribing' | 'analyzing' | 'reporting'

export interface JobStatusResponse {
  job_id: string
  status: JobStatus
  stage: JobStage | null
  session_id: string | null
  error_message: string | null
}

export type AnalysisTier = 'standard' | 'deep'

// 処理中のジョブ、または閉じていない直近の失敗
export interface ActiveJob {
  job_id: string
  status: JobStatus
  stage: JobStage | null
  analysis_tier: AnalysisTier | null
  original_filename: string | null
  created_at: string
  error_message: string | null
  refunded: boolean
  session_id: string | null
  reported: boolean
}

export interface ActiveJobResponse {
  job: ActiveJob | null
  // 完了・失敗メールを送る設定か(「メールでお知らせします」の出し分けに使う)
  email_notifications: boolean
}

export interface UploadAttempt {
  attempt_id: string
  status: 'started' | 'accepted' | 'failed' | 'abandoned'
  job_id: string | null
}

// アップロード(POST /api/analyze)が失敗した理由。画面の文言は呼び出し側で決める
//   network:      通信が切れた・応答が無い(サーバーに届いたかは分からない)
//   too_large:    手前のプロキシがサイズで拒否した(413)
//   rejected:     サーバーが理由つきで断った(400 拡張子・サイズ / 402 クレジット不足)。detail をそのまま出す
//   server:       5xx など
//   unauthorized: ログイン切れ(ログイン画面へ移動済み)
export type UploadErrorKind = 'network' | 'too_large' | 'rejected' | 'server' | 'unauthorized'

export class UploadError extends Error {
  kind: UploadErrorKind
  status: number
  detail: string | null

  constructor(kind: UploadErrorKind, status: number, detail: string | null = null) {
    super(detail || `upload ${kind} (${status})`)
    this.name = 'UploadError'
    this.kind = kind
    this.status = status
    this.detail = detail
  }
}

function parseDetail(text: string): string | null {
  try {
    const detail = JSON.parse(text)?.detail
    return typeof detail === 'string' && detail ? detail : null
  } catch {
    return null
  }
}

// fetch はアップロードの進み具合を取れないため、XMLHttpRequest で送る
function uploadForm<T>(
  path: string,
  formData: FormData,
  onProgress?: (loaded: number, total: number) => void,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${API_URL}${path}`)
    const token = getToken()
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`)

    if (onProgress) {
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) onProgress(e.loaded, e.total)
      }
    }
    xhr.onload = () => {
      const { status } = xhr
      if (status >= 200 && status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as T)
        } catch {
          // 受付はされたが応答が読めない。呼び出し側がジョブの有無を確かめる
          reject(new UploadError('network', status))
        }
        return
      }
      if (status === 401) {
        removeToken()
        window.location.href = '/login'
        reject(new UploadError('unauthorized', status))
        return
      }
      if (status === 413) {
        reject(new UploadError('too_large', status))
        return
      }
      const detail = parseDetail(xhr.responseText)
      if (status >= 400 && status < 500 && detail) {
        reject(new UploadError('rejected', status, detail))
        return
      }
      reject(new UploadError('server', status, detail))
    }
    xhr.onerror = () => reject(new UploadError('network', 0))
    xhr.onabort = () => reject(new UploadError('network', 0))
    xhr.ontimeout = () => reject(new UploadError('network', 0))
    xhr.send(formData)
  })
}

export const analyze = {
  async submitAnalysis(
    file: File,
    sessionType: 'initial' | 'follow_up' = 'initial',
    analysisTier: AnalysisTier = 'standard',
    options: { attemptId?: string | null; onProgress?: (loaded: number, total: number) => void } = {},
  ): Promise<JobAcceptedResponse> {
    const formData = new FormData()
    formData.append('file', file)
    formData.append('session_type', sessionType)
    formData.append('analysis_tier', analysisTier)
    if (options.attemptId) formData.append('attempt_id', options.attemptId)
    return uploadForm('/api/analyze', formData, options.onProgress)
  },

  async getJobStatus(jobId: string): Promise<JobStatusResponse> {
    return apiRequest('GET', `/api/analyze/status/${jobId}`)
  },

  async getActiveJob(): Promise<ActiveJobResponse> {
    return apiRequest('GET', '/api/analyze/jobs/active')
  },

  async dismissJob(jobId: string): Promise<{ success: boolean }> {
    return apiRequest('POST', `/api/analyze/jobs/${jobId}/dismiss`)
  },

  async reportJob(jobId: string): Promise<{ success: boolean }> {
    return apiRequest('POST', `/api/analyze/jobs/${jobId}/report`)
  },

  // アップロードの試行の記録(計測用)。失敗しても画面の動作には影響させないこと
  async createAttempt(data: {
    file_ext: string | null
    file_size_bytes: number
    analysis_tier: AnalysisTier
  }): Promise<UploadAttempt> {
    return apiRequest('POST', '/api/analyze/attempts', data)
  },

  async getAttempt(attemptId: string): Promise<UploadAttempt> {
    return apiRequest('GET', `/api/analyze/attempts/${attemptId}`)
  },

  async markAttemptFailed(attemptId: string, errorDetail: string): Promise<UploadAttempt> {
    return apiRequest('PATCH', `/api/analyze/attempts/${attemptId}`, {
      status: 'failed',
      error_detail: errorDetail,
    })
  },

  async reportAttempt(attemptId: string): Promise<{ success: boolean }> {
    return apiRequest('POST', `/api/analyze/attempts/${attemptId}/report`)
  },
}

// ---- Feedback ----

export interface CouponInfo {
  id: string
  code: string
  discount_amount: number
  expires_at: string
  used_at: string | null
  created_at: string
}

export interface FeedbackSubmitResponse {
  success: boolean
  coupon: CouponInfo | null
}

export const feedback = {
  async submit(
    sessionId: string,
    data: { satisfaction: number; accuracy: number; comment: string },
  ): Promise<FeedbackSubmitResponse> {
    return apiRequest('POST', `/api/feedback/${sessionId}`, data)
  },
}

// ---- Coupons ----

export const coupons = {
  async list(): Promise<CouponInfo[]> {
    return apiRequest('GET', '/api/coupons')
  },
}

// ---- Admin ----

export interface AdminFeedback {
  id: string
  session_id: string
  user_name: string
  user_email: string
  satisfaction: number
  accuracy: number
  comment: string | null
  created_at: string
}

export interface AdminTrendDataPoint {
  date: string
  analysis_count: number
  avg_score: number | null
  avg_satisfaction: number | null
  avg_accuracy: number | null
}

export const admin = {
  async listUsers(): Promise<UserInfo[]> {
    return apiRequest('GET', '/api/admin/users')
  },

  async updateCredits(userId: string, amount: number): Promise<{ user_id: string; new_credits: number }> {
    return apiRequest('PATCH', `/api/admin/users/${userId}/credits`, { amount })
  },

  async toggleAdmin(userId: string): Promise<{ user_id: string; is_admin: boolean }> {
    return apiRequest('PATCH', `/api/admin/users/${userId}/toggle-admin`)
  },

  async listFeedbacks(): Promise<AdminFeedback[]> {
    return apiRequest('GET', '/api/admin/feedbacks')
  },

  async listTrends(): Promise<AdminTrendDataPoint[]> {
    return apiRequest('GET', '/api/admin/trends')
  },
}

// ---- Credits ----

export interface CreditRecord {
  id: string
  amount: number
  reason: string
  created_at: string
}

export const credits = {
  async getHistory(): Promise<CreditRecord[]> {
    return apiRequest('GET', '/api/credits')
  },
}

// ---- Notices ----

export interface Notice {
  id: string
  title: string
  body: string
  published_at: string | null
  is_published: boolean
  created_at: string
}

export const notices = {
  async getLatest(): Promise<Notice | null> {
    return apiRequest('GET', '/api/notices/latest')
  },

  async get(id: string): Promise<Notice> {
    return apiRequest('GET', `/api/notices/${id}`)
  },

  async markAsRead(id: string): Promise<{ success: boolean }> {
    return apiRequest('POST', `/api/notices/${id}/read`)
  },
}

// ---- Payments ----

export const payments = {
  async createCheckout(pack: PackKey, couponCode?: string): Promise<{ url: string }> {
    return apiRequest('POST', '/api/payments/checkout', { pack, coupon_code: couponCode || null })
  },

  // 90日パスの決済へ(クーポンは使えない)
  async createPassCheckout(): Promise<{ url: string }> {
    return apiRequest('POST', '/api/payments/checkout-pass')
  },
}

// ---- Mentors ----

export interface MentorInfo {
  id: string
  user_id: string
  display_name: string
  credential: string
  coaching_years: number
  bio: string
  photo_url: string | null
  specialties: string[]
  client_type: string
  style_note: string | null
  session_duration_minutes: number | null
  session_price_jpy: number | null
  contact_url: string
  sns_url: string | null
  is_active: boolean
  view_count: number
  click_count: number
  created_at: string
  updated_at: string
}

export interface AdminMentorInfo {
  id: string
  user_id: string
  user_name: string
  user_email: string
  display_name: string
  credential: string
  coaching_years: number
  bio: string
  photo_url: string | null
  specialties: string[]
  client_type: string
  contact_url: string
  is_active: boolean
  mentor_status: string
  created_at: string
}

export interface MentorApplyData {
  display_name: string
  credential: string
  coaching_years: number
  bio: string
  photo_url?: string | null
  specialties: string[]
  client_type: string
  style_note?: string | null
  session_duration_minutes?: number | null
  session_price_jpy?: number | null
  contact_url: string
  sns_url?: string | null
}

export const mentors = {
  async apply(data: MentorApplyData): Promise<{ success: boolean }> {
    return apiRequest('POST', '/api/mentors/apply', data)
  },

  async list(credential?: string, specialty?: string): Promise<MentorInfo[]> {
    const params = new URLSearchParams()
    if (credential) params.set('credential', credential)
    if (specialty) params.set('specialty', specialty)
    const qs = params.toString()
    return apiRequest('GET', `/api/mentors${qs ? `?${qs}` : ''}`)
  },

  async get(id: string): Promise<MentorInfo> {
    return apiRequest('GET', id === 'me' ? '/api/mentors/me' : `/api/mentors/${id}`)
  },

  async updateProfile(data: Partial<MentorApplyData>): Promise<MentorInfo> {
    return apiRequest('PATCH', '/api/mentors/profile', data)
  },

  async trackView(): Promise<{ success: boolean }> {
    return apiRequest('POST', '/api/mentors/track/view')
  },

  async trackClick(mentorId: string): Promise<{ success: boolean }> {
    return apiRequest('POST', `/api/mentors/${mentorId}/track/click`)
  },

  async recommend(competencies: string[]): Promise<MentorInfo[]> {
    return apiRequest('GET', `/api/mentors/recommend?competencies=${competencies.join(',')}`)
  },

  async uploadPhoto(file: File): Promise<{ url: string }> {
    const formData = new FormData()
    formData.append('file', file)
    return apiRequest('POST', '/api/mentors/upload-photo', formData, true)
  },
}

export const adminMentors = {
  async list(): Promise<AdminMentorInfo[]> {
    return apiRequest('GET', '/api/admin/mentors')
  },

  async approve(userId: string): Promise<{ success: boolean }> {
    return apiRequest('PATCH', `/api/admin/mentors/${userId}/approve`)
  },

  async reject(userId: string): Promise<{ success: boolean }> {
    return apiRequest('PATCH', `/api/admin/mentors/${userId}/reject`)
  },

  async toggleActive(userId: string): Promise<{ success: boolean }> {
    return apiRequest('PATCH', `/api/admin/mentors/${userId}/toggle-active`)
  },
}

export interface AdminPurchase {
  id: string
  user_name: string
  user_email: string
  credits: number
  // 実支払額(クーポン適用後)。記録を始める前の購入は null
  amount_jpy?: number | null
  created_at: string
}

export const adminPurchases = {
  async list(): Promise<AdminPurchase[]> {
    return apiRequest('GET', '/api/admin/purchases')
  },
}

export const adminNotices = {
  async list(): Promise<Notice[]> {
    return apiRequest('GET', '/api/admin/notices')
  },

  async create(data: { title: string; body: string; published_at: string | null; is_published: boolean }): Promise<Notice> {
    return apiRequest('POST', '/api/admin/notices', data)
  },

  async update(id: string, data: Partial<{ title: string; body: string; published_at: string | null; is_published: boolean }>): Promise<Notice> {
    return apiRequest('PUT', `/api/admin/notices/${id}`, data)
  },

  async delete(id: string): Promise<{ success: boolean }> {
    return apiRequest('DELETE', `/api/admin/notices/${id}`)
  },
}
