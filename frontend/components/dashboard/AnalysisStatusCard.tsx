'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { analyze, ActiveJob, JobStage } from '@/lib/api'

// ホームの最上部(お知らせバナーの直下)に出す、分析の状況。
// 分析画面を閉じたあとでも「処理中」「失敗した」が分かるようにする。
// 表示するものが無いときは何も出さない。

const POLL_INTERVAL_MS = 10000

const STAGE_LABEL: Record<JobStage, string> = {
  converting: '音声変換中',
  transcribing: '文字起こし中',
  analyzing: 'AI分析中',
  reporting: 'レポート生成中',
}

function formatStartedAt(iso: string): string {
  const d = new Date(iso)
  const time = d.toLocaleTimeString('ja-JP', { hour: '2-digit', minute: '2-digit' })
  const isToday = d.toDateString() === new Date().toDateString()
  if (isToday) return time
  return `${d.toLocaleDateString('ja-JP', { month: 'numeric', day: 'numeric' })} ${time}`
}

type ReportState = 'idle' | 'sending' | 'sent' | 'failed'

export default function AnalysisStatusCard({
  job,
  emailNotifications,
  onChanged,
}: {
  // 処理中のジョブ、または閉じていない直近の失敗(GET /api/analyze/jobs/active)
  job: ActiveJob | null
  emailNotifications: boolean
  // 完了・失敗・閉じる で状況が変わったとき。親が状況・残高・セッション一覧を取り直す
  onChanged: () => void
}) {
  const [stage, setStage] = useState<JobStage | null>(job?.stage ?? null)
  const [completedSessionId, setCompletedSessionId] = useState<string | null>(null)
  const [completedFilename, setCompletedFilename] = useState<string | null>(null)
  const [reportState, setReportState] = useState<ReportState>('idle')

  const jobId = job?.job_id ?? null
  const isProcessing = job?.status === 'pending' || job?.status === 'processing'

  // 処理中の間だけ、10秒おきに状況を取り直す
  useEffect(() => {
    if (!jobId || !isProcessing) return
    let stopped = false
    setStage(job?.stage ?? null)

    const timer = setInterval(async () => {
      try {
        const status = await analyze.getJobStatus(jobId)
        if (stopped) return
        if (status.status === 'completed') {
          stopped = true
          clearInterval(timer)
          setCompletedSessionId(status.session_id)
          setCompletedFilename(job?.original_filename ?? null)
          onChanged()
        } else if (status.status === 'failed') {
          stopped = true
          clearInterval(timer)
          onChanged()
        } else {
          setStage(status.stage)
        }
      } catch {
        // 一時的な通信の失敗は無視して、次の回で取り直す
      }
    }, POLL_INTERVAL_MS)

    return () => {
      stopped = true
      clearInterval(timer)
    }
    // job の中身ではなく、どのジョブを見ているかだけで張り直す
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, isProcessing])

  useEffect(() => {
    setReportState('idle')
  }, [jobId])

  const handleReport = async () => {
    if (!jobId || reportState === 'sending') return
    setReportState('sending')
    try {
      await analyze.reportJob(jobId)
      setReportState('sent')
    } catch {
      setReportState('failed')
    }
  }

  const handleDismiss = async () => {
    if (!jobId) return
    await analyze.dismissJob(jobId).catch(() => {})
    onChanged()
  }

  // 完了(このページを開いている間に終わった場合)
  if (completedSessionId && !isProcessing && job?.status !== 'failed') {
    return (
      <div className="ds-card" style={{ marginBottom: '0.75rem', borderLeft: '3px solid var(--teal)' }} role="status">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
          <div style={{ minWidth: 0 }}>
            <p style={{ fontSize: 14, fontWeight: 700, color: 'var(--teal)', margin: 0 }}>分析が完了しました</p>
            {completedFilename && (
              <p style={{ fontSize: 12, color: 'var(--txt3)', margin: '2px 0 0', wordBreak: 'break-all' }}>{completedFilename}</p>
            )}
          </div>
          <Link href={`/report/${completedSessionId}`} className="btn-create" style={{ textDecoration: 'none', flexShrink: 0 }}>
            レポートを見る
          </Link>
        </div>
      </div>
    )
  }

  if (!job) return null

  if (isProcessing) {
    const detail = [job.original_filename, `${formatStartedAt(job.created_at)}に開始`].filter(Boolean).join('、')
    return (
      <div className="ds-card" style={{ marginBottom: '0.75rem', borderLeft: '3px solid var(--purple)' }} role="status">
        <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
          <div style={{ minWidth: 0, flex: 1 }}>
            <p style={{ fontSize: 14, fontWeight: 700, color: 'var(--txt)', margin: 0, wordBreak: 'break-all' }}>
              分析中です（{detail}）
            </p>
            <p style={{ fontSize: 13, color: 'var(--txt2)', margin: '6px 0 0', lineHeight: 1.7 }}>
              {emailNotifications
                ? '完了したらメールでお知らせします。このページは閉じても大丈夫です。'
                : 'このページは閉じても大丈夫です。完了すると、ここにレポートへのリンクが出ます。'}
            </p>
            <p style={{ fontSize: 12, color: 'var(--txt3)', margin: '6px 0 0' }}>
              いまの段階: {stage ? STAGE_LABEL[stage] : '受付済み'}
            </p>
          </div>
          <Link href="/analyze" className="btn-cancel-sm" style={{ textDecoration: 'none', flexShrink: 0 }}>
            進み具合を見る
          </Link>
        </div>
      </div>
    )
  }

  if (job.status !== 'failed') return null

  const reported = reportState === 'sent' || (job.reported && reportState === 'idle')
  return (
    <div className="ds-card" style={{ marginBottom: '0.75rem', borderLeft: '3px solid var(--coral)' }} role="alert">
      <p style={{ fontSize: 14, fontWeight: 700, color: 'var(--coral)', margin: 0 }}>分析を完了できませんでした</p>
      {job.original_filename && (
        <p style={{ fontSize: 12, color: 'var(--txt3)', margin: '2px 0 0', wordBreak: 'break-all' }}>
          {job.original_filename}（{formatStartedAt(job.created_at)}に開始）
        </p>
      )}
      <p style={{ fontSize: 13, color: 'var(--txt)', margin: '8px 0 0', lineHeight: 1.7 }}>
        {job.error_message || '分析に失敗しました。'}
      </p>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginTop: 12 }}>
        <Link href="/analyze" className="btn-create" style={{ textDecoration: 'none' }}>
          もう一度アップロードする
        </Link>
        {reported ? (
          <span style={{ fontSize: 12, color: 'var(--txt3)' }}>報告を受け付けました。ありがとうございます。</span>
        ) : (
          <button className="btn-cancel-sm" onClick={handleReport} disabled={reportState === 'sending'}>
            {reportState === 'sending' ? '送信中...' : '不具合を報告する'}
          </button>
        )}
        <button className="btn-cancel-sm" onClick={handleDismiss}>閉じる</button>
      </div>
      {reportState === 'failed' && (
        <p style={{ fontSize: 12, color: 'var(--coral)', margin: '8px 0 0' }}>
          報告を送れませんでした。時間をおいてもう一度お試しください。
        </p>
      )}
    </div>
  )
}
