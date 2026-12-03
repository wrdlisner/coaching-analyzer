'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { useRouter } from 'next/navigation'
import Link from 'next/link'
import { auth, analyze, getToken, ActivePass, AnalysisTier, JobStage, UploadError, UserInfo } from '@/lib/api'
import { RECORDING_GUIDE_ENABLED, RECORDING_GUIDE_PATH } from '@/lib/features'

type Step = 1 | 2 | 3
type SessionType = 'initial' | 'follow_up'
// ステップ3の中の区切り。アップロード中はページを閉じられない。受付後は閉じてよい
type Phase = 'uploading' | 'processing'

const TIER_INFO: Record<AnalysisTier, { label: string; credits: number; desc: string }> = {
  standard: { label: '通常分析', credits: 1, desc: '標準AIモデルによる8コンピテンシー分析' },
  deep: { label: 'ディープ分析', credits: 2, desc: '上位AIモデルによる深掘り分析。コメント・改善提案がより詳細になります' },
}

const MAX_FILE_BYTES = 500 * 1024 * 1024
const LARGE_VIDEO_BYTES = 100 * 1024 * 1024
const POLL_INTERVAL_MS = 5000
// ポーリングがこの回数続けて失敗したら「接続が不安定です」を出す(ポーリング自体は続ける)
const POLL_UNSTABLE_AFTER = 6

// ステップ3の段階表示。1つ目だけ実測の%を出し、2つ目以降はサーバーが返す段階に合わせて切り替える
// (推定の%は出さない。「95%から進まない」を作らないため)
const STAGE_STEPS = ['アップロード', '音声変換', '文字起こし', 'AI分析・レポート生成']

function currentStageIndex(phase: Phase, stage: JobStage | null): number {
  if (phase === 'uploading') return 0
  if (stage === 'transcribing') return 2
  if (stage === 'analyzing' || stage === 'reporting') return 3
  return 1
}

// この分析を何で払うか。サーバーの受付と同じ順序で決める:
// 有効な90日パスの残りが足りればパス、足りなければクレジット、どちらも足りなければ null
type PaySource = 'pass' | 'credit' | null

function paySourceFor(cost: number, credits: number, pass: ActivePass | null): PaySource {
  if (pass && pass.analysis_remaining >= cost) return 'pass'
  if (credits >= cost) return 'credit'
  return null
}

// クレジット消費の同意文。90日パスで払える場合はパスの文言にし、クレジットに切り替わる場合はその旨を足す
function chargeConsentItem(credits: number, pass: ActivePass | null): string {
  if (!pass) {
    return '分析にクレジットを消費することに同意します（通常分析: 1 ／ ディープ分析: 2、現在: ' + credits + ' クレジット）'
  }
  const standard = TIER_INFO.standard.credits
  const deep = TIER_INFO.deep.credits
  let text = `90日パスを利用します（あと${pass.analysis_remaining}回分。通常分析1回につき${standard}回分、ディープ分析1回につき${deep}回分を消費）`
  if (pass.analysis_remaining < deep) {
    text += `。ディープ分析はパスの残りが足りないため、クレジットを消費します（${deep}クレジット、現在: ${credits} クレジット）`
  }
  return text
}

function disclaimerItems(credits: number, pass: ActivePass | null): string[] {
  return [
    '本ツールのセッション分析はAI（Claude）が自動的に行います',
    '分析結果はICF公式の評価ではなく、参考情報です',
    '分析データはサービス改善のために利用される場合があります（データには個人が特定される情報は含まれません）',
    '文字起こしテキストが逐語録ダウンロード機能のため分析結果と共に保存されること（180日後に自動削除・音声ファイルは分析後に即削除）に同意します',
    chargeConsentItem(credits, pass),
  ]
}

function formatMb(bytes: number): string {
  return (bytes / 1024 / 1024).toFixed(1)
}

// アップロードの失敗を画面の文言に直す。HTTPステータスなどの生の文字列は出さない。
// 「クレジットは消費されていません」は、ジョブが作られていないことと残高を確認できたときだけ入れる
// (90日パスで払うはずだった分析では「パスの利用回数は消費されていません」)
function uploadErrorMessage(err: unknown, confirmedNoCharge: boolean, byPass: boolean): string {
  const noCharge = !confirmedNoCharge ? '' : byPass ? 'パスの利用回数は消費されていません。' : 'クレジットは消費されていません。'
  if (err instanceof UploadError) {
    if (err.kind === 'rejected' && err.detail) return err.detail
    if (err.kind === 'too_large') {
      return 'ファイルが大きすぎて受け付けられませんでした。音声のみのファイル（m4a・mp3）でお試しください。'
    }
    if (err.kind === 'network') {
      return `アップロードが途中で切れました。${noCharge}通信環境を確認して、もう一度お試しください。`
    }
  }
  return `サーバー側で問題が起きました。${noCharge}時間をおいてもう一度お試しください。`
}

// 計測用に残す、画面が受け取ったエラーの中身(利用者には見せない)
function uploadErrorDetail(err: unknown): string {
  if (err instanceof UploadError) {
    return `${err.kind} HTTP ${err.status}${err.detail ? ` ${err.detail}` : ''}`
  }
  return err instanceof Error ? err.message : 'unknown'
}

interface ErrorInfo {
  message: string
  // 「不具合を報告する」の送り先。ジョブがあればジョブ、無ければアップロードの試行
  jobId?: string | null
  attemptId?: string | null
  // 以前の失敗(ページを開いたときに残っていたもの)。閉じるとダッシュボードからも消える
  previous?: boolean
  reported?: boolean
}

type ReportState = 'idle' | 'sending' | 'sent' | 'failed'

export default function AnalyzePage() {
  const router = useRouter()
  const [step, setStep] = useState<Step>(1)
  const [credits, setCredits] = useState<number>(0)
  // 同意の状態は項目数から作る(項目を足したときにチェック漏れのまま進めないように)
  const [consents, setConsents] = useState<boolean[]>(() => disclaimerItems(0, null).map(() => false))
  // 有効な90日パス(無ければ null)。残高と一緒に取り直す
  const [activePass, setActivePass] = useState<ActivePass | null>(null)
  const applyBalance = useCallback((u: UserInfo) => {
    setCredits(u.credits)
    setActivePass(u.active_pass ?? null)
  }, [])
  const [file, setFile] = useState<File | null>(null)
  const [sessionType, setSessionType] = useState<SessionType>('initial')
  const [analysisTier, setAnalysisTier] = useState<AnalysisTier>('standard')
  const [dragOver, setDragOver] = useState(false)
  const [fileError, setFileError] = useState('')
  const [error, setError] = useState<ErrorInfo | null>(null)
  const [reportState, setReportState] = useState<ReportState>('idle')

  // 進み具合
  const [phase, setPhase] = useState<Phase>('uploading')
  const [upload, setUpload] = useState({ loaded: 0, total: 0 })
  const [stage, setStage] = useState<JobStage | null>(null)
  const [jobId, setJobId] = useState<string | null>(null)
  const [jobFilename, setJobFilename] = useState<string | null>(null)
  const [pollUnstable, setPollUnstable] = useState(false)
  const [completedSessionId, setCompletedSessionId] = useState<string | null>(null)
  const [emailNotifications, setEmailNotifications] = useState(false)
  // まだ一度も分析が完了していない人か(録音の準備ガイドへの案内を出す)
  const [firstTimer, setFirstTimer] = useState(false)

  const fileInputRef = useRef<HTMLInputElement>(null)
  // ポーリングの中から「いま何を表示しているか」を見るための控え
  const viewRef = useRef({ step, phase, consented: false })

  const items = disclaimerItems(credits, activePass)
  const allConsentsChecked = items.every((_, i) => consents[i] === true)
  viewRef.current = { step, phase, consented: allConsentsChecked }
  const isUploading = step === 3 && phase === 'uploading'

  useEffect(() => {
    if (!getToken()) {
      router.push('/login')
      return
    }
    auth.getMe().then((u) => {
      applyBalance(u)
      setFirstTimer(u.first_analysis_at === null)
    }).catch(() => router.push('/login'))
    // 処理中のジョブがあれば、進み具合の表示から再開する
    analyze.getActiveJob().then((res) => {
      setEmailNotifications(res.email_notifications)
      const job = res.job
      if (!job) return
      if (job.status === 'pending' || job.status === 'processing') {
        setJobId(job.job_id)
        setJobFilename(job.original_filename)
        setStage(job.stage)
        setPhase('processing')
        setStep(3)
      } else if (job.status === 'failed') {
        setError({
          message: job.error_message || '分析に失敗しました',
          jobId: job.job_id,
          previous: true,
          reported: job.reported,
        })
      }
    }).catch(() => {})
  }, [router, applyBalance])

  // アップロード中だけ、ページを離れる前にブラウザ標準の確認を出す(受付後は出さない)
  useEffect(() => {
    if (!isUploading) return
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [isUploading])

  // ジョブの完了を待つ。分析はサーバー側で進むので、ここは表示を追いかけるだけ
  useEffect(() => {
    if (!jobId) return
    let failures = 0
    let stopped = false

    const check = async () => {
      try {
        const status = await analyze.getJobStatus(jobId)
        if (stopped) return
        failures = 0
        setPollUnstable(false)
        if (status.status === 'completed' && status.session_id) {
          stopped = true
          clearInterval(timer)
          setJobId(null)
          const watching = viewRef.current.step === 3 && viewRef.current.phase === 'processing'
          if (watching) {
            router.push(`/report/${status.session_id}`)
          } else {
            // 別のファイルを選んでいる最中などは、勝手に移動させない
            setCompletedSessionId(status.session_id)
          }
        } else if (status.status === 'failed') {
          stopped = true
          clearInterval(timer)
          setJobId(null)
          setError({ message: status.error_message || '分析に失敗しました', jobId })
          setReportState('idle')
          // 進み具合の表示から戻す。ページを開き直した直後などで同意が済んでいなければ、確認事項から
          if (viewRef.current.step === 3 && viewRef.current.phase === 'processing') {
            setStep(viewRef.current.consented ? 2 : 1)
          }
          // 失敗時はバックエンドがクレジット(またはパスの回数)を戻すため、残高を取り直して反映する
          auth.getMe().then(applyBalance).catch(() => {})
        } else {
          setStage(status.stage)
        }
      } catch {
        if (stopped) return
        failures += 1
        if (failures >= POLL_UNSTABLE_AFTER) setPollUnstable(true)
      }
    }

    const timer = setInterval(check, POLL_INTERVAL_MS)
    check()
    return () => {
      stopped = true
      clearInterval(timer)
    }
  }, [jobId, router, applyBalance])

  const handleFileChange = (selected: File | null) => {
    if (!selected) return
    const ext = selected.name.split('.').pop()?.toLowerCase()
    if (!['mp3', 'mp4', 'm4a'].includes(ext || '')) {
      setFileError('mp3、mp4、m4aファイルのみ対応しています')
      return
    }
    if (selected.size > MAX_FILE_BYTES) {
      setFileError('ファイルサイズは500MB以下にしてください')
      return
    }
    setFileError('')
    setFile(selected)
  }

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault()
    setDragOver(false)
    handleFileChange(e.dataTransfer.files[0])
  }

  const startWatching = (newJobId: string, filename: string) => {
    setJobFilename(filename)
    setStage(null)
    setPollUnstable(false)
    setCompletedSessionId(null)
    setPhase('processing')
    setJobId(newJobId)
    // 受付時にクレジット(またはパスの回数)が減算されるので、残高を取り直す
    auth.getMe().then(applyBalance).catch(() => {})
  }

  const handleStartAnalysis = async () => {
    if (!file) return
    const target = file
    const tier = analysisTier
    // この分析をパスで払うはずだったか(失敗時の文言に使う)
    const byPass = paySourceFor(TIER_INFO[tier].credits, credits, activePass) === 'pass'
    setError(null)
    setReportState('idle')
    setUpload({ loaded: 0, total: target.size })
    setPhase('uploading')
    setStep(3)

    // 試行の記録(計測用)。作れなくてもアップロードは続ける
    let attemptId: string | null = null
    try {
      const attempt = await analyze.createAttempt({
        file_ext: target.name.split('.').pop()?.toLowerCase() || null,
        file_size_bytes: target.size,
        analysis_tier: tier,
      })
      attemptId = attempt.attempt_id
    } catch {
      // 無視する
    }

    try {
      const accepted = await analyze.submitAnalysis(target, sessionType, tier, {
        attemptId,
        onProgress: (loaded, total) => setUpload({ loaded, total }),
      })
      startWatching(accepted.job_id, target.name)
      return
    } catch (err: unknown) {
      if (err instanceof UploadError && err.kind === 'unauthorized') return

      // 応答だけが失われて、サーバー側ではジョブが作られていることがある。
      // そのままエラーにすると再アップロードでクレジットを二重に消費するため、先に確かめる
      let lookupOk = false
      let createdJobId: string | null = null
      try {
        if (attemptId) {
          const attempt = await analyze.getAttempt(attemptId)
          createdJobId = attempt.job_id
        } else {
          const active = await analyze.getActiveJob()
          const job = active.job
          if (
            job && (job.status === 'pending' || job.status === 'processing') &&
            job.original_filename === target.name
          ) {
            createdJobId = job.job_id
          }
        }
        lookupOk = true
      } catch {
        // 確かめられなかった
      }
      if (createdJobId) {
        startWatching(createdJobId, target.name)
        return
      }

      const balanceOk = await auth.getMe()
        .then((u) => { applyBalance(u); return true })
        .catch(() => false)
      if (attemptId) analyze.markAttemptFailed(attemptId, uploadErrorDetail(err)).catch(() => {})

      setError({ message: uploadErrorMessage(err, lookupOk && balanceOk, byPass), attemptId })
      setStep(2)
    }
  }

  const handleReport = async () => {
    if (!error || reportState === 'sending') return
    setReportState('sending')
    try {
      if (error.jobId) await analyze.reportJob(error.jobId)
      else if (error.attemptId) await analyze.reportAttempt(error.attemptId)
      setReportState('sent')
    } catch {
      setReportState('failed')
    }
  }

  const handleCloseError = () => {
    if (error?.previous && error.jobId) analyze.dismissJob(error.jobId).catch(() => {})
    setError(null)
    setReportState('idle')
  }

  const cost = TIER_INFO[analysisTier].credits
  const afterCredits = credits - cost
  // 選んでいる分析プランを何で払うか / 通常分析を1回でも払えるか
  const paySource = paySourceFor(cost, credits, activePass)
  const canStart = paySourceFor(TIER_INFO.standard.credits, credits, activePass) !== null
  const stageNow = currentStageIndex(phase, stage)
  const uploadPct = upload.total > 0 ? Math.min(100, Math.floor((upload.loaded / upload.total) * 100)) : 0
  const showLargeVideoNote = !!file && file.name.toLowerCase().endsWith('.mp4') && file.size > LARGE_VIDEO_BYTES
  const canReport = !!error && (!!error.jobId || !!error.attemptId)
  const alreadyReported = reportState === 'sent' || (!!error?.reported && reportState === 'idle')

  return (
    <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
      <div className="w-full max-w-xl">
        {/* Back button */}
        {!isUploading && (
          <div className="mb-4">
            <a href="/dashboard" className="text-sm text-gray-500 hover:text-gray-700 flex items-center gap-1">
              ← ダッシュボードに戻る
            </a>
          </div>
        )}

        {/* Step indicators */}
        <div className="flex items-center justify-center gap-4 mb-8">
          {[1, 2, 3].map((n) => (
            <div key={n} className="flex items-center gap-2">
              <div
                className={`w-8 h-8 rounded-full flex items-center justify-center text-sm font-bold ${
                  step === n
                    ? 'bg-[var(--purple)] text-white'
                    : step > n
                    ? 'bg-green-500 text-white'
                    : 'bg-gray-200 text-gray-500'
                }`}
              >
                {step > n ? '✓' : n}
              </div>
              <span
                className={`text-sm hidden sm:block ${
                  step === n ? 'text-[var(--purple)] font-medium' : 'text-gray-500'
                }`}
              >
                {n === 1 ? '確認事項' : n === 2 ? 'ファイル選択' : '分析中'}
              </span>
              {n < 3 && <div className="w-8 h-px bg-gray-300" />}
            </div>
          ))}
        </div>

        {/* Credit balance badge (persistent across steps) */}
        <div className="mb-6 rounded-lg border border-[var(--purple-l)] bg-[var(--purple-l)]/60 px-4 py-3">
          {activePass && (
            <div className="flex items-center justify-center gap-2 text-sm mb-1">
              <span className="text-gray-500">🎫 90日パス</span>
              <span className="font-bold text-gray-800">あと {activePass.analysis_remaining}回分</span>
              {step === 2 && paySource === 'pass' && (
                <>
                  <span className="text-gray-400">→</span>
                  <span className="font-bold text-[var(--purple)]">
                    分析後 あと {activePass.analysis_remaining - cost}回分
                  </span>
                </>
              )}
            </div>
          )}
          <div className="flex items-center justify-center gap-2 text-sm">
            <span className="text-gray-500">💳 クレジット</span>
            <span className="font-bold text-gray-800">現在 {credits}</span>
            {step === 2 && paySource !== 'pass' && (
              <>
                <span className="text-gray-400">→</span>
                <span className={`font-bold ${afterCredits < 0 ? 'text-red-500' : 'text-[var(--purple)]'}`}>
                  {afterCredits < 0 ? '不足' : `分析後 ${afterCredits}`}
                </span>
              </>
            )}
          </div>
          {step === 2 && activePass && paySource === 'credit' && (
            <p className="text-center text-xs text-amber-700 mt-1">
              パスの残りが足りないため、この分析はクレジットを消費します
            </p>
          )}
          <p className="text-center text-xs text-gray-400 mt-1">
            {activePass
              ? '分析が失敗した場合、パスの利用回数は消費されません（クレジットで払った場合は自動的に返却されます）'
              : '分析が失敗した場合、消費したクレジットは自動的に返却されます'}
          </p>
        </div>

        {/* 別のファイルを選んでいる間も、処理中・完了が分かるようにする */}
        {step !== 3 && jobId && (
          <div className="mb-4 rounded-lg border border-[var(--purple-l)] bg-[var(--purple-l)] px-4 py-3 text-sm text-gray-700 flex items-center justify-between gap-3">
            <span className="min-w-0 break-all">
              分析中のファイルがあります{jobFilename ? `（${jobFilename}）` : ''}。
            </span>
            <button
              onClick={() => setStep(3)}
              className="text-[var(--purple)] font-medium underline flex-shrink-0"
            >
              進み具合を見る
            </button>
          </div>
        )}
        {step !== 3 && completedSessionId && (
          <div className="mb-4 rounded-lg border border-green-200 bg-green-50 px-4 py-3 text-sm text-green-700 flex items-center justify-between gap-3">
            <span>分析が完了しました。</span>
            <Link href={`/report/${completedSessionId}`} className="font-medium underline flex-shrink-0">
              レポートを見る
            </Link>
          </div>
        )}

        {/* アップロード・分析の失敗 */}
        {step !== 3 && error && (
          <div className="mb-4 bg-red-50 border border-red-200 rounded-lg px-4 py-3" role="alert">
            <p className="text-sm text-red-700">
              {error.previous ? '前回の分析を完了できませんでした。' : ''}{error.message}
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
              {RECORDING_GUIDE_ENABLED && (
                <Link href={RECORDING_GUIDE_PATH} target="_blank" className="text-[var(--purple)] underline">
                  録音の準備ガイド
                </Link>
              )}
              {canReport && (
                alreadyReported ? (
                  <span className="text-gray-500">報告を受け付けました。ありがとうございます。</span>
                ) : (
                  <button
                    onClick={handleReport}
                    disabled={reportState === 'sending'}
                    className="text-[var(--purple)] underline disabled:opacity-50"
                  >
                    {reportState === 'sending' ? '送信中...' : '不具合を報告する'}
                  </button>
                )
              )}
              {reportState === 'failed' && (
                <span className="text-red-600">報告を送れませんでした。時間をおいてもう一度お試しください。</span>
              )}
              <button onClick={handleCloseError} className="text-gray-500 underline ml-auto">
                閉じる
              </button>
            </div>
          </div>
        )}

        {/* Step 1: Consent */}
        {step === 1 && (
          <div className="card">
            <h1 className="text-xl font-bold text-gray-900 mb-2">確認事項</h1>
            <p className="text-sm text-gray-500 mb-6">
              以下の内容をご確認のうえ、すべてにチェックしてください
            </p>
            <div className="space-y-4">
              {items.map((item, i) => (
                <label key={i} className="flex items-start gap-3 cursor-pointer">
                  <input
                    type="checkbox"
                    className="mt-0.5 w-4 h-4 accent-[var(--purple)] rounded border-gray-300"
                    checked={consents[i] === true}
                    onChange={(e) => {
                      const next = items.map((_, j) => consents[j] === true)
                      next[i] = e.target.checked
                      setConsents(next)
                    }}
                  />
                  <span className="text-sm text-gray-700">{item}</span>
                </label>
              ))}
            </div>
            <div className="mt-5 text-center">
              <Link href="/data-policy" target="_blank" className="text-xs text-[var(--purple)] hover:text-[var(--purple-m)] underline">
                データの取り扱いについて詳しく見る →
              </Link>
            </div>

            <button
              onClick={() => setStep(2)}
              disabled={!allConsentsChecked || !canStart}
              className="btn-primary w-full mt-4 py-3"
            >
              {!canStart ? 'クレジット不足' : '次へ：ファイル選択'}
            </button>
            {!canStart && (
              <p className="text-center text-xs text-red-500 mt-2">
                クレジットが不足しています。フィードバックやXシェアで獲得できます。
              </p>
            )}
          </div>
        )}

        {/* Step 2: Session type + File upload */}
        {step === 2 && (
          <div className="card space-y-6">
            <div>
              <h1 className="text-xl font-bold text-gray-900 mb-1">セッション情報・ファイル選択</h1>
              <p className="text-sm text-gray-500">mp3 / mp4 / m4a 形式、最大500MB</p>
              {firstTimer && RECORDING_GUIDE_ENABLED && (
                <p className="text-sm text-gray-600 mt-2">
                  録音がまだの方、ファイルの場所が分からない方は →{' '}
                  <Link href={RECORDING_GUIDE_PATH} target="_blank" className="text-[var(--purple)] underline">
                    録音の準備ガイド
                  </Link>
                </p>
              )}
            </div>

            {/* Analysis tier */}
            <div>
              <p className="text-sm font-medium text-gray-700 mb-3">分析プラン</p>
              <div className="flex flex-col sm:flex-row gap-3">
                {(Object.keys(TIER_INFO) as AnalysisTier[]).map((tierKey) => {
                  const info = TIER_INFO[tierKey]
                  const tierSource = paySourceFor(info.credits, credits, activePass)
                  const insufficient = tierSource === null
                  return (
                    <label
                      key={tierKey}
                      className={`flex-1 border-2 rounded-lg px-4 py-3 transition-colors ${
                        insufficient
                          ? 'border-gray-100 bg-gray-50 opacity-60 cursor-not-allowed'
                          : analysisTier === tierKey
                          ? 'border-[var(--purple)] bg-[var(--purple-l)] cursor-pointer'
                          : 'border-gray-200 hover:border-gray-300 cursor-pointer'
                      }`}
                    >
                      <div className="flex items-center gap-2">
                        <input
                          type="radio"
                          name="analysisTier"
                          value={tierKey}
                          checked={analysisTier === tierKey}
                          disabled={insufficient}
                          onChange={() => setAnalysisTier(tierKey)}
                          className="accent-[var(--purple)]"
                        />
                        <span className="text-sm font-bold text-gray-800">{info.label}</span>
                        <span className={`ml-auto text-xs font-medium rounded-full px-2 py-0.5 ${
                          tierKey === 'deep' ? 'bg-[var(--purple-l)] text-[var(--purple)]' : 'bg-gray-100 text-gray-600'
                        }`}>
                          {tierSource === 'pass' ? `パス${info.credits}回分` : `${info.credits}クレジット`}
                        </span>
                      </div>
                      <p className="text-xs text-gray-500 mt-2 leading-relaxed">{info.desc}</p>
                      {insufficient && (
                        <p className="text-xs text-red-500 mt-1">クレジットが不足しています</p>
                      )}
                    </label>
                  )
                })}
              </div>
              <p className="text-xs text-gray-400 mt-2 leading-relaxed">
                通常分析は日々のセッション後の振り返りに。ディープ分析は、資格申請前の提出セッション選びや、伸び悩みを感じたときの&quot;精密検査&quot;に。
              </p>
            </div>

            {/* Session type */}
            <div>
              <p className="text-sm font-medium text-gray-700 mb-3">セッション種別</p>
              <div className="flex gap-3">
                {[
                  { value: 'initial', label: '初回セッション' },
                  { value: 'follow_up', label: '継続セッション（2回目以降）' },
                ].map((opt) => (
                  <label
                    key={opt.value}
                    className={`flex-1 flex items-center gap-2 border-2 rounded-lg px-4 py-3 cursor-pointer transition-colors ${
                      sessionType === opt.value
                        ? 'border-[var(--purple)] bg-[var(--purple-l)]'
                        : 'border-gray-200 hover:border-gray-300'
                    }`}
                  >
                    <input
                      type="radio"
                      name="sessionType"
                      value={opt.value}
                      checked={sessionType === opt.value}
                      onChange={() => setSessionType(opt.value as SessionType)}
                      className="accent-[var(--purple)]"
                    />
                    <span className="text-sm font-medium text-gray-700">{opt.label}</span>
                  </label>
                ))}
              </div>
              {sessionType === 'follow_up' && (
                <p className="text-xs text-gray-500 mt-2">
                  ※ 契約・守秘義務説明など初回固有の評価項目は「継続セッションのため評価対象外」と表示されます
                </p>
              )}
            </div>

            {/* File drop zone */}
            <div
              className={`border-2 border-dashed rounded-xl p-8 text-center cursor-pointer transition-colors ${
                dragOver
                  ? 'border-[var(--purple-m)] bg-[var(--purple-l)]'
                  : file
                  ? 'border-green-400 bg-green-50'
                  : 'border-gray-300 hover:border-[var(--purple-m)] hover:bg-[var(--purple-l)]/50'
              }`}
              onClick={() => fileInputRef.current?.click()}
              onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
              onDragLeave={() => setDragOver(false)}
              onDrop={handleDrop}
            >
              <input
                ref={fileInputRef}
                type="file"
                accept=".mp3,.mp4,.m4a"
                className="hidden"
                onChange={(e) => handleFileChange(e.target.files?.[0] || null)}
              />
              {file ? (
                <div>
                  <div className="text-4xl mb-2">✓</div>
                  <p className="font-medium text-green-700 break-all">{file.name}</p>
                  <p className="text-sm text-gray-500 mt-1">
                    {formatMb(file.size)} MB
                  </p>
                  <button
                    onClick={(e) => { e.stopPropagation(); setFile(null) }}
                    className="text-xs text-gray-400 hover:text-gray-600 mt-2 underline"
                  >
                    ファイルを変更
                  </button>
                </div>
              ) : (
                <div>
                  <div className="text-4xl mb-2 text-gray-300">+</div>
                  <p className="text-gray-600 font-medium">ここにファイルをドロップ</p>
                  <p className="text-sm text-gray-400 mt-1">またはクリックして選択</p>
                </div>
              )}
            </div>

            {showLargeVideoNote && (
              <div className="bg-amber-50 border border-amber-200 rounded-lg px-4 py-3 text-sm text-amber-700">
                動画ファイルは大きいため、アップロードに時間がかかります。音声のみのファイル（m4a・mp3）があれば、そちらが速く確実です。
              </div>
            )}

            {fileError && (
              <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg px-4 py-3">
                {fileError}
              </div>
            )}

            <div className="flex gap-3">
              <button onClick={() => setStep(1)} className="btn-secondary flex-1 py-3">
                戻る
              </button>
              <button
                onClick={handleStartAnalysis}
                disabled={!file || paySource === null}
                className="btn-primary flex-1 py-3"
              >
                {TIER_INFO[analysisTier].label}を開始する（{paySource === 'pass' ? `パス${cost}回分` : `${cost}クレジット`}）
              </button>
            </div>
          </div>
        )}

        {/* Step 3: アップロードと分析の進み具合 */}
        {step === 3 && (
          <div className="card py-8 space-y-6">
            <div>
              <h1 className="text-xl font-bold text-gray-900 mb-1">
                {phase === 'uploading' ? 'アップロード中です' : '分析中です'}
              </h1>
              {(phase === 'uploading' ? file?.name : jobFilename) && (
                <p className="text-sm text-gray-500 break-all">
                  {phase === 'uploading' ? file?.name : jobFilename}
                </p>
              )}
            </div>

            <ol className="space-y-3">
              {STAGE_STEPS.map((label, i) => {
                const isDone = i < stageNow
                const isActive = i === stageNow
                return (
                  <li
                    key={label}
                    className={`rounded-lg border px-4 py-3 transition-colors ${
                      isDone ? 'border-green-200 bg-green-50' :
                      isActive ? 'border-[var(--purple-l)] bg-[var(--purple-l)]' :
                      'border-gray-100 bg-gray-50'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-3">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className={`w-5 h-5 rounded-full flex items-center justify-center text-xs font-bold flex-shrink-0 ${
                          isDone ? 'bg-green-500 text-white' :
                          isActive ? 'bg-[var(--purple)] text-white' :
                          'bg-gray-200 text-gray-500'
                        }`}>
                          {isDone ? '✓' : i + 1}
                        </span>
                        <span className={`text-sm font-medium ${
                          isDone ? 'text-green-700' :
                          isActive ? 'text-[var(--purple)]' :
                          'text-gray-500'
                        }`}>
                          {label}{isActive ? '中' : isDone ? '完了' : ''}
                        </span>
                      </div>
                      {isActive && i === 0 && (
                        <span className="text-xs text-[var(--purple)] flex-shrink-0 tabular-nums">
                          {uploadPct}%（{formatMb(upload.loaded)} / {formatMb(upload.total)} MB）
                        </span>
                      )}
                      {isActive && i > 0 && (
                        <span
                          className="w-4 h-4 border-2 border-[var(--purple-l)] border-t-[var(--purple)] rounded-full animate-spin flex-shrink-0"
                          aria-hidden="true"
                        />
                      )}
                    </div>
                    {isActive && i === 0 && (
                      <div
                        className="mt-2 w-full bg-white/60 rounded-full h-1.5 overflow-hidden"
                        role="progressbar"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={uploadPct}
                        aria-label="アップロードの進み具合"
                      >
                        <div
                          className="bg-[var(--purple)] h-1.5 rounded-full transition-all duration-300"
                          style={{ width: `${uploadPct}%` }}
                        />
                      </div>
                    )}
                    {isActive && i === 0 && uploadPct === 100 && (
                      <p className="text-xs text-[var(--purple)] mt-1">送信が終わりました。受付を確認しています...</p>
                    )}
                  </li>
                )
              })}
            </ol>

            {phase === 'uploading' ? (
              <div className="bg-amber-50 border border-amber-200 rounded-lg px-4 py-3 text-sm text-amber-700">
                アップロード中です。終わるまでこのページを開いたままにしてください。
              </div>
            ) : (
              <div className="bg-green-50 border border-green-200 rounded-lg px-4 py-3 text-sm text-green-700">
                アップロードが完了しました。ここからはページを閉じても分析は続きます。
                {emailNotifications
                  ? '完了したらメールでお知らせします。'
                  : '結果はダッシュボードから確認できます。'}
              </div>
            )}

            {phase === 'processing' && pollUnstable && (
              <div className="bg-amber-50 border border-amber-200 rounded-lg px-4 py-3 text-sm text-amber-700" role="status">
                接続が不安定です。分析はサーバー側で続いています。
                {emailNotifications
                  ? '完了したらメールでお知らせします。'
                  : '結果はダッシュボードから確認できます。'}
              </div>
            )}

            {phase === 'processing' && (
              <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
                <p className="text-gray-500">文字起こしとAI分析には数分かかります。</p>
                <button
                  onClick={() => { setFile(null); setFileError(''); setStep(allConsentsChecked ? 2 : 1) }}
                  className="text-[var(--purple)] underline"
                >
                  別のセッションも分析する
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
