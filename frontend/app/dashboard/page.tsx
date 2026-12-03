'use client'

import { useEffect, useState, Suspense } from 'react'
import dynamic from 'next/dynamic'
import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import {
  auth, sessions, credits, coupons, notices, payments, insights, meta, analyze, removeToken,
  UserInfo, SessionSummary, CreditRecord, Notice, CouponInfo, ProfileInsightPayload, ActiveJobResponse,
} from '@/lib/api'
import { engineBadgeLabel } from '@/lib/format'
import { LOW_CREDIT_THRESHOLD, PackOption, toPackOptions } from '@/components/dashboard/constants'
import { fetchPackOffer, fetchPassOnSale, PackKey, PassOnSale } from '@/lib/offers'
import PassStatusCard from '@/components/dashboard/PassStatusCard'
import PurchaseConfirmModal from '@/components/dashboard/PurchaseConfirmModal'
import CreditGuideModal from '@/components/dashboard/CreditGuideModal'
import ScoreTrendChart from '@/components/dashboard/ScoreTrendChart'
import SessionListSection from '@/components/dashboard/SessionListSection'
import DiffCommentCard from '@/components/dashboard/DiffCommentCard'
import CreditPurchaseCard from '@/components/dashboard/CreditPurchaseCard'
import AccountSettings from '@/components/dashboard/AccountSettings'
import TopbarMenu from '@/components/dashboard/TopbarMenu'
import PersonCard from '@/components/dashboard/PersonCard'
import RadarChartSVG from '@/components/dashboard/RadarChartSVG'
import AiCommentCard from '@/components/dashboard/AiCommentCard'
import GrowthReportsCard from '@/components/dashboard/GrowthReportsCard'
import AnalysisStatusCard from '@/components/dashboard/AnalysisStatusCard'
import FirstAnalysisSteps from '@/components/dashboard/FirstAnalysisSteps'
import { RECORDING_GUIDE_ENABLED, RECORDING_GUIDE_PATH } from '@/lib/features'

// パスの購入確認は、販売中で、開いたときにだけ読み込む
const PassConfirmModal = dynamic(() => import('@/components/dashboard/PassConfirmModal'), { ssr: false })

// 決済完了の直後は、Webhook の反映が少し遅れることがある。パスが見えるまで取り直す間隔と回数
const PASS_SUCCESS_RETRY_MS = 3000
const PASS_SUCCESS_RETRIES = 5

// settings はタブには出さず、上部メニューの「アカウント設定」から開く
type DashTab = 'home' | 'profile' | 'settings'

function DashboardContent() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const paymentStatus = searchParams.get('payment')
  const mentorApplied = searchParams.get('mentor_applied')

  const [activeTab, setActiveTab] = useState<DashTab>(() => {
    const tab = searchParams.get('tab')
    return tab === 'profile' || tab === 'settings' ? tab : 'home'
  })
  const [user, setUser] = useState<UserInfo | null>(null)
  const [sessionList, setSessionList] = useState<SessionSummary[]>([])
  const [creditHistory, setCreditHistory] = useState<CreditRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [notice, setNotice] = useState<Notice | null>(null)
  const [noticeDismissed, setNoticeDismissed] = useState(false)
  const [couponList, setCouponList] = useState<CouponInfo[]>([])
  const [couponCode, setCouponCode] = useState('')
  const [showCreditGuide, setShowCreditGuide] = useState(false)
  const [selectedPack, setSelectedPack] = useState<PackKey | null>(null)
  // 販売中のパックと金額(APIから取得)。null = 取得中、[] = 取得できなかった
  const [packOptions, setPackOptions] = useState<PackOption[] | null>(null)
  // 販売中の90日パス。販売していない間は null(パスの購入導線をどこにも出さない)
  const [passOffer, setPassOffer] = useState<PassOnSale | null>(null)
  const [showPassModal, setShowPassModal] = useState(false)
  const [passLoading, setPassLoading] = useState(false)
  const [passError, setPassError] = useState('')
  const [purchaseLoading, setPurchaseLoading] = useState(false)
  const [purchaseError, setPurchaseError] = useState('')
  const [isDark, setIsDark] = useState(false)
  const [showMentorCongrats, setShowMentorCongrats] = useState(false)
  const [insight, setInsight] = useState<ProfileInsightPayload | null>(null)
  const [engineVersion, setEngineVersion] = useState<string | null>(null)
  // 処理中のジョブ・閉じていない失敗(分析画面を閉じたあとでも状況が分かるようにする)
  const [jobInfo, setJobInfo] = useState<ActiveJobResponse | null>(null)
  // 処理中のジョブの有無を確かめ終えたか(確かめる前に3ステップ案内を出さないため)
  const [jobChecked, setJobChecked] = useState(false)

  useEffect(() => {
    const stored = localStorage.getItem('theme')
    if (stored === 'dark') setIsDark(true)
    else if (stored === 'light') setIsDark(false)
    else setIsDark(window.matchMedia('(prefers-color-scheme: dark)').matches)
  }, [])

  const toggleTheme = () => {
    const next = !isDark
    setIsDark(next)
    const cls = next ? 'dark' : 'light'
    document.documentElement.classList.remove('dark', 'light')
    document.documentElement.classList.add(cls)
    localStorage.setItem('theme', cls)
  }

  const switchTab = (tab: DashTab) => {
    setActiveTab(tab)
    // タブをURLに同期（直リンク・リロード対応）。既存パラメータは維持
    const params = new URLSearchParams(searchParams.toString())
    if (tab === 'home') params.delete('tab')
    else params.set('tab', tab)
    const qs = params.toString()
    router.replace(`/dashboard${qs ? `?${qs}` : ''}`, { scroll: false })
  }

  useEffect(() => {
    const load = async () => {
      try {
        const [userData, sessionsData, creditsData, couponsData] = await Promise.all([
          auth.getMe(), sessions.list(), credits.getHistory(), coupons.list(),
        ])
        setUser(userData)
        setSessionList(sessionsData)
        setCreditHistory(creditsData)
        setCouponList(couponsData)

        // おめでとう通知：承認済みで未表示なら表示
        if (userData.mentor_status === 'approved' && userData.role === 'mentor') {
          const key = `mentor_congrats_seen_${userData.id}`
          if (!localStorage.getItem(key)) setShowMentorCongrats(true)
        }

      } catch {
        router.push('/login')
      } finally {
        setLoading(false)
      }
    }
    load()
    analyze.getActiveJob().then(setJobInfo).catch(() => {}).finally(() => setJobChecked(true))
    notices.getLatest().then(setNotice).catch(() => {})
    insights.getMe().then(res => setInsight(res.payload)).catch(() => {})
    meta.getEngine().then(res => setEngineVersion(res.engine_version)).catch(() => {})
    fetchPackOffer().then(res => setPackOptions(toPackOptions(res.packs))).catch(() => setPackOptions([]))
    fetchPassOnSale().then(setPassOffer)
  }, [router])

  // パスの決済から戻った直後: パスが見えるまで、ユーザー情報を何度か取り直す
  const activePass = user?.active_pass ?? null
  const waitingForPass = paymentStatus === 'pass_success' && !!user && !activePass
  useEffect(() => {
    if (!waitingForPass) return
    let tries = 0
    const timer = setInterval(() => {
      tries += 1
      auth.getMe().then(setUser).catch(() => {})
      if (tries >= PASS_SUCCESS_RETRIES) clearInterval(timer)
    }, PASS_SUCCESS_RETRY_MS)
    return () => clearInterval(timer)
  }, [waitingForPass])

  // 分析が完了・失敗した、失敗の表示を閉じた、のあとに取り直す
  // (失敗時はクレジットが返却され、完了時はセッションが増えるため、残高と一覧も取り直す)
  // ユーザー情報とジョブは同時に差し替える(初回分析の完了直後に、3ステップ案内が一瞬出るのを防ぐ)
  const handleJobChanged = () => {
    Promise.all([auth.getMe(), analyze.getActiveJob()])
      .then(([userData, jobData]) => { setUser(userData); setJobInfo(jobData) })
      .catch(() => {})
    sessions.list().then(setSessionList).catch(() => {})
    credits.getHistory().then(setCreditHistory).catch(() => {})
  }

  const handleDismissNotice = async () => {
    if (notice) {
      await notices.markAsRead(notice.id).catch(() => {})
      setNoticeDismissed(true)
    }
  }

  const handleLogout = () => { removeToken(); router.push('/login') }

  const handlePurchase = async () => {
    if (!selectedPack) return
    setPurchaseLoading(true); setPurchaseError('')
    try {
      const { url } = await payments.createCheckout(selectedPack, couponCode.trim() || undefined)
      window.location.href = url
    } catch (err: unknown) {
      setPurchaseError(err instanceof Error ? err.message : '決済の開始に失敗しました')
      setPurchaseLoading(false)
    }
  }

  const handleOpenPurchaseModal = (pack: PackKey) => {
    setSelectedPack(pack); setCouponCode(''); setPurchaseError('')
  }

  const handleClosePurchaseModal = () => {
    setSelectedPack(null); setCouponCode(''); setPurchaseError(''); setPurchaseLoading(false)
  }

  const handleOpenPassModal = () => { setPassError(''); setShowPassModal(true) }
  const handleClosePassModal = () => { setShowPassModal(false); setPassError(''); setPassLoading(false) }
  const handlePurchasePass = async () => {
    setPassLoading(true); setPassError('')
    try {
      const { url } = await payments.createPassCheckout()
      window.location.href = url
    } catch (err: unknown) {
      setPassError(err instanceof Error ? err.message : '決済の開始に失敗しました')
      setPassLoading(false)
    }
  }

  const selectedPackOption = selectedPack ? packOptions?.find(o => o.pack === selectedPack) ?? null : null

  // グラフ右上に表示する現行エンジン表記（ユーザーの目標資格からモードを決定）
  const currentEngineLabel = engineVersion
    ? engineBadgeLabel(user?.icf_level === 'acc' ? 'acc' : 'standard', engineVersion)
    : null

  // 「はじめての分析まで、3ステップ」を出すか。
  // まだ一度も分析が完了しておらず(first_analysis_at が null)、処理中のジョブも無いときだけ出す。
  // セッションが保存期間を過ぎて消えた人は first_analysis_at が残るので出ない。
  // 項目自体が無い応答(バックエンドが古い)のときは出さない
  const activeJobStatus = jobInfo?.job?.status
  const jobInProgress = activeJobStatus === 'pending' || activeJobStatus === 'processing'
  const showFirstSteps = !!user && user.first_analysis_at === null && jobChecked && !jobInProgress

  if (loading) {
    return (
      <div style={{ minHeight: '100vh', background: 'var(--bg)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <span style={{ color: 'var(--txt3)', fontSize: 14 }}>読み込み中...</span>
      </div>
    )
  }

  return (
    <div style={{ minHeight: '100vh', background: 'var(--bg)', fontFamily: "'Hiragino Sans','Hiragino Kaku Gothic ProN','Noto Sans JP',sans-serif", fontSize: 14, color: 'var(--txt)' }}>
      {showCreditGuide && <CreditGuideModal packs={packOptions} onClose={() => setShowCreditGuide(false)} />}
      {selectedPackOption && (
        <PurchaseConfirmModal
          option={selectedPackOption}
          couponCode={couponCode}
          onCouponChange={setCouponCode}
          onConfirm={handlePurchase}
          onClose={handleClosePurchaseModal}
          loading={purchaseLoading}
          error={purchaseError}
        />
      )}
      {showPassModal && passOffer && (
        <PassConfirmModal
          offer={passOffer}
          onConfirm={handlePurchasePass}
          onClose={handleClosePassModal}
          loading={passLoading}
          error={passError}
        />
      )}

      {/* Topbar */}
      <nav className="topbar">
        <div className="topbar-logo">
          <div className="logo-icon">CA</div>
          Coachmark
        </div>
        <div className="topbar-right">
          <button className="credit-badge" onClick={() => setShowCreditGuide(true)}>
            ⬡ {user?.credits} クレジット
          </button>
          <TopbarMenu
            user={user}
            isDark={isDark}
            onToggleTheme={toggleTheme}
            onOpenSettings={() => { switchTab('settings'); window.scrollTo({ top: 0 }) }}
            onLogout={handleLogout}
          />
        </div>
      </nav>

      {/* Tabs */}
      <div className="tabs">
        <button className={`tab${activeTab === 'home' ? ' active' : ''}`} onClick={() => switchTab('home')}>
          ホーム
        </button>
        <button className={`tab${activeTab === 'profile' ? ' active' : ''}`} onClick={() => switchTab('profile')}>
          プロフィール
        </button>
      </div>

      <main style={{ maxWidth: 900, margin: '0 auto', padding: '1.25rem 1.5rem' }}>

        {/* ── ホームタブ ──「今日使う」: 分析の実行と時系列データ ── */}
        {activeTab === 'home' && (
          <div>
            {/* Notice banner */}
            {notice && !noticeDismissed && (
              <div className="notif">
                <Link href={`/notices/${notice.id}`} className="notif-left" style={{ textDecoration: 'none' }}>
                  <span className="notif-tag">NEW</span>
                  <span className="notif-text">{notice.title}</span>
                  <span className="notif-date">
                    {notice.published_at
                      ? new Date(notice.published_at).toLocaleDateString('ja-JP', { year: 'numeric', month: '2-digit', day: '2-digit' })
                      : ''}
                  </span>
                  <span style={{ fontSize: 11, color: 'var(--purple)', flexShrink: 0, fontWeight: 500 }}>詳細を見る →</span>
                </Link>
                <button className="notif-close" onClick={handleDismissNotice} aria-label="閉じる">✕</button>
              </div>
            )}

            {/* 分析の状況（処理中・失敗）。お知らせバナーの直下に置く */}
            <AnalysisStatusCard
              job={jobInfo?.job ?? null}
              emailNotifications={jobInfo?.email_notifications ?? false}
              onChanged={handleJobChanged}
            />

            {/* はじめての分析まで、3ステップ（未分析の人だけ）。分析の状況カードの下に置く */}
            {showFirstSteps && user && (
              <FirstAnalysisSteps
                credits={user.credits}
                emailNotifications={jobInfo?.email_notifications ?? false}
              />
            )}

            {/* 90日パス利用中（分析の状況カードと3ステップ案内の下に置く） */}
            {activePass && <PassStatusCard pass={activePass} />}

            {/* おめでとう通知（承認時・初回のみ） */}
            {showMentorCongrats && (
              <div style={{ background: 'var(--teal-l)', border: '1px solid var(--teal)', borderRadius: 'var(--r)', padding: '16px 20px', marginBottom: '1.25rem', display: 'flex', alignItems: 'flex-start', gap: 14 }}>
                <span style={{ fontSize: 28, flexShrink: 0 }}>🎉</span>
                <div style={{ flex: 1 }}>
                  <p style={{ fontWeight: 700, fontSize: 15, color: 'var(--teal)', margin: '0 0 4px' }}>おめでとうございます！メンターコーチとして承認されました</p>
                  <p style={{ fontSize: 13, color: 'var(--txt2)', margin: '0 0 10px', lineHeight: 1.6 }}>プロフィールがメンター一覧に公開されています。プロフィールの編集やMCQガイドはメンター向けメニューからご確認ください。</p>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <a href="/mentors/profile/edit" className="btn-create" style={{ fontSize: 12 }}>プロフィールを確認</a>
                    <button
                      onClick={() => {
                        if (user) localStorage.setItem(`mentor_congrats_seen_${user.id}`, '1')
                        setShowMentorCongrats(false)
                      }}
                      className="btn-cancel-sm"
                      style={{ fontSize: 12 }}
                    >
                      閉じる
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* Mentor application result */}
            {mentorApplied === '1' && (
              <div style={{ background: 'var(--teal-l)', border: '0.5px solid var(--teal)', borderRadius: 'var(--rs)', padding: '12px 16px', fontSize: 13, color: 'var(--teal)', fontWeight: 500, marginBottom: '1.25rem' }}>
                メンター申請を受け付けました。審査結果をお待ちください。
              </div>
            )}

            {/* Payment result messages */}
            {paymentStatus === 'success' && (
              <div style={{ background: 'var(--teal-l)', border: '0.5px solid var(--teal)', borderRadius: 'var(--rs)', padding: '12px 16px', fontSize: 13, color: 'var(--teal)', fontWeight: 500, marginBottom: '1.25rem' }}>
                購入完了！クレジットが追加されました。
              </div>
            )}
            {paymentStatus === 'pass_success' && (
              <div style={{ background: 'var(--teal-l)', border: '0.5px solid var(--teal)', borderRadius: 'var(--rs)', padding: '12px 16px', fontSize: 13, color: 'var(--teal)', fontWeight: 500, marginBottom: '1.25rem' }} role="status">
                {activePass
                  ? `購入完了！90日パスをご利用いただけます（${new Date(activePass.ends_at).toLocaleDateString('ja-JP', { year: 'numeric', month: 'long', day: 'numeric' })}まで・分析${activePass.analysis_limit}回分）。`
                  : '購入が完了しました。パスの反映まで少し時間がかかることがあります。しばらくしても表示されない場合は、ページを再読み込みしてください。'}
              </div>
            )}
            {paymentStatus === 'cancel' && (
              <div style={{ background: 'var(--amber-l)', border: '0.5px solid var(--amber)', borderRadius: 'var(--rs)', padding: '12px 16px', fontSize: 13, color: 'var(--amber)', fontWeight: 500, marginBottom: '1.25rem' }}>
                購入をキャンセルしました。
              </div>
            )}

            {/* Mentor section */}
            {user?.role === 'mentor' ? (
              <div className="ds-card" style={{ marginBottom: '0.75rem', borderLeft: '3px solid var(--purple)' }}>
                <h2 style={{ fontSize: 14, fontWeight: 700, color: 'var(--txt)', marginBottom: 8, marginTop: 0 }}>── メンター向け ──</h2>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <a href="/mentors/profile/edit" className="btn-cancel-sm">プロフィール編集</a>
                  <a href="/mentors/mcq-guide" className="btn-cancel-sm">MCQガイド</a>
                  <a href="/mentors" className="btn-cancel-sm">一覧プレビュー</a>
                </div>
              </div>
            ) : user?.mentor_status === 'pending' ? (
              <div className="ds-card" style={{ marginBottom: '0.75rem', background: 'var(--amber-l)', border: '0.5px solid var(--amber)' }}>
                <p style={{ fontSize: 13, color: 'var(--amber)', fontWeight: 600, margin: 0 }}>⏳ メンター審査中です</p>
                <p style={{ fontSize: 12, color: 'var(--txt2)', marginTop: 4, marginBottom: 0 }}>申請内容を確認中です。しばらくお待ちください。</p>
              </div>
            ) : user?.mentor_status === 'rejected' ? (
              <div className="ds-card" style={{ marginBottom: '0.75rem' }}>
                <p style={{ fontSize: 13, color: 'var(--coral)', fontWeight: 600, margin: 0 }}>今回はご登録いただけませんでした</p>
                <div style={{ marginTop: 8 }}>
                  <a href="/mentors/apply" className="btn-cancel-sm">再度申請する</a>
                </div>
              </div>
            ) : user?.mentor_status === 'none' ? (
              <div className="ds-card" style={{ marginBottom: '0.75rem' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
                  <div>
                    <p style={{ fontSize: 13, fontWeight: 600, color: 'var(--txt)', margin: 0 }}>メンターコーチとして登録する</p>
                    <p style={{ fontSize: 12, color: 'var(--txt3)', marginTop: 2, marginBottom: 0 }}>PCC・MCC保有者向け。コーチングツールを使いながらメンタリング活動ができます。</p>
                  </div>
                  <a href="/mentors/apply" className="btn-cancel-sm" style={{ flexShrink: 0 }}>登録申請 →</a>
                </div>
              </div>
            ) : null}

            {/* Hero banner（3ステップ案内が出ている間は出さない。同じ行き先のボタンが並ぶため） */}
            {!showFirstSteps && (
              <div className="hero">
                <div>
                  <h2>新しい分析を始める</h2>
                  <p>通常分析 1クレジット・ディープ分析 2クレジット ／ 現在 {user?.credits} クレジット保有</p>
                  <button className="hero-link" onClick={() => setShowCreditGuide(true)}>
                    クレジットを増やすには？→
                  </button>
                </div>
                <Link href="/analyze" className="hero-btn">分析を開始</Link>
              </div>
            )}

            {/* 前回からの差分コメント（最新分析分） */}
            <DiffCommentCard sessionList={sessionList} />

            {/* Score trend chart */}
            {sessionList.length >= 2 && (
              <div className="ds-card" style={{ marginBottom: '0.75rem' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12 }}>
                  <h2 style={{ fontSize: 14, fontWeight: 700, color: 'var(--txt)', margin: 0 }}>スコア推移</h2>
                  {currentEngineLabel && (
                    <span className="engine-badge" title="現在の評価モード・分析エンジンバージョン">{currentEngineLabel}</span>
                  )}
                </div>
                <ScoreTrendChart sessionList={sessionList} />
              </div>
            )}

            {/* Session list */}
            {/* 未分析の人には「まだ分析したセッションはありません」を出さない（3ステップ案内か、分析中の表示が代わりになる） */}
            <SessionListSection
              sessionList={sessionList}
              hideEmpty={showFirstSteps || (jobInProgress && user?.first_analysis_at === null)}
            />

            {/* クレジット購入（残高が少ないときのみホームに表示。通常はプロフィール側アカウント設定） */}
            {/* 90日パスの利用中は出さない（上の「90日パス利用中」が代わりになる） */}
            {user && !activePass && user.credits <= LOW_CREDIT_THRESHOLD ? (
              <CreditPurchaseCard
                packs={packOptions}
                onSelect={handleOpenPurchaseModal}
                note={`残りクレジットが少なくなっています（現在 ${user.credits} クレジット）`}
                passOffer={passOffer}
                activePass={activePass}
                onSelectPass={handleOpenPassModal}
              />
            ) : (
              <p style={{ fontSize: 12, color: 'var(--txt3)', margin: '0 0 0.75rem' }}>
                クレジットの購入・友達紹介は
                <button onClick={() => switchTab('profile')} style={{ fontSize: 12, color: 'var(--purple)', background: 'none', border: 'none', cursor: 'pointer', fontWeight: 600, padding: '0 2px', textDecoration: 'underline' }}>
                  プロフィールのアカウント設定
                </button>
                から
              </p>
            )}
          </div>
        )}

        {/* ── プロフィールタブ ──「自分を知る」: 集約された自己像と設定 ── */}
        {activeTab === 'profile' && user && (
          <div>
            {/* 本人カード */}
            <PersonCard
              user={user}
              insight={insight}
              sessionCount={sessionList.length}
              onUserUpdate={setUser}
            />

            {/* レーダーチャート + AIコメント（2カラム） */}
            <div className="two-col" style={{ marginBottom: '0.75rem' }}>
              <div className="ds-card" style={{ marginBottom: 0 }}>
                <h2 style={{ fontSize: 14, fontWeight: 700, color: 'var(--txt)', margin: '0 0 8px' }}>コンピテンシーバランス</h2>
                <p style={{ fontSize: 11, color: 'var(--txt3)', margin: '0 0 8px' }}>直近5回の分析の平均（5.0満点）</p>
                <RadarChartSVG sessionList={sessionList} />
              </div>
              <div className="ds-card" style={{ marginBottom: 0 }}>
                <h2 style={{ fontSize: 14, fontWeight: 700, color: 'var(--txt)', margin: '0 0 12px' }}>🤖 AIから見たあなた</h2>
                <AiCommentCard insight={insight} />
              </div>
            </div>

            {/* 半期成長レポート / 成長記録PDF（2カラム） */}
            <GrowthReportsCard sessionCount={sessionList.length} />
          </div>
        )}

        {/* ── アカウント設定 ── 上部メニューから開く */}
        {activeTab === 'settings' && user && (
          <AccountSettings
            user={user}
            couponList={couponList}
            creditHistory={creditHistory}
            packs={packOptions}
            onSelectPack={handleOpenPurchaseModal}
            passOffer={passOffer}
            onSelectPass={handleOpenPassModal}
            onUserUpdate={setUser}
          />
        )}
      </main>

      <footer style={{ borderTop: '0.5px solid var(--border)', background: 'var(--surface)', marginTop: '2rem', padding: '1.5rem' }}>
        <div style={{ maxWidth: 900, margin: '0 auto', display: 'flex', justifyContent: 'center', gap: 20, flexWrap: 'wrap' }}>
          {RECORDING_GUIDE_ENABLED && (
            <Link href={RECORDING_GUIDE_PATH} style={{ fontSize: 12, color: 'var(--txt3)', textDecoration: 'underline' }}>録音の準備ガイド</Link>
          )}
          <Link href="/data-policy" style={{ fontSize: 12, color: 'var(--txt3)', textDecoration: 'underline' }}>データの取り扱い</Link>
          <Link href="/tokusho" style={{ fontSize: 12, color: 'var(--txt3)', textDecoration: 'underline' }}>特定商取引法に基づく表記</Link>
          <Link href="/updates" style={{ fontSize: 12, color: 'var(--txt3)', textDecoration: 'underline' }}>アップデート情報</Link>
        </div>
      </footer>
    </div>
  )
}

export default function DashboardPage() {
  return (
    <Suspense fallback={
      <div style={{ minHeight: '100vh', background: 'var(--bg)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <span style={{ color: 'var(--txt3)' }}>読み込み中...</span>
      </div>
    }>
      <DashboardContent />
    </Suspense>
  )
}
