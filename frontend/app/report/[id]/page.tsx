'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter, useParams } from 'next/navigation'
import { sessions, credits, feedback, getToken, SessionSummary } from '@/lib/api'
import { normalizeEngine } from '@/lib/format'
import ReportBody from '@/components/report/ReportBody'

export default function ReportPage() {
  const router = useRouter()
  const params = useParams()
  const id = params.id as string

  const [session, setSession] = useState<SessionSummary | null>(null)
  const [loading, setLoading] = useState(true)
  const [pdfLoading, setPdfLoading] = useState(false)
  const [docxLoading, setDocxLoading] = useState(false)

  const handleDownloadTranscript = async () => {
    setDocxLoading(true)
    try {
      const blob = await sessions.downloadTranscript(id)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `transcript_${id}.docx`
      a.click()
      URL.revokeObjectURL(url)
    } catch {
      alert('逐語録のダウンロードに失敗しました')
    } finally {
      setDocxLoading(false)
    }
  }

  useEffect(() => {
    if (!getToken()) {
      router.push('/login')
      return
    }
    sessions.get(id)
      .then((sessionData) => setSession(sessionData))
      .catch(() => router.push('/dashboard'))
      .finally(() => setLoading(false))
  }, [id, router])

  const handleDownloadPdf = async () => {
    setPdfLoading(true)
    try {
      const token = getToken()
      const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'
      const res = await fetch(`${apiUrl}/api/sessions/${id}/pdf`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!res.ok) throw new Error('PDF download failed')
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `coaching_report_${id}.pdf`
      a.click()
      URL.revokeObjectURL(url)
    } catch {
      alert('PDFのダウンロードに失敗しました')
    } finally {
      setPdfLoading(false)
    }
  }

if (loading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-gray-500">読み込み中...</div>
      </div>
    )
  }

  if (!session) return null

  const analysisTier = session.scores?.analysis_tier
  const engineInfo = normalizeEngine(session)

  return (
    <div className="min-h-screen bg-gray-50">
      {/* Header */}
      <header className="bg-white border-b border-gray-200">
        <div className="max-w-4xl mx-auto px-4 py-4 flex items-center justify-between">
          <Link href="/dashboard" className="flex items-center gap-1 text-sm text-gray-600 hover:text-gray-900 font-medium">
            ← ダッシュボードに戻る
          </Link>
          <div className="flex items-center gap-2">
            <h1 className="font-bold text-gray-900">分析レポート</h1>
            {/* analysis_tier はティア機能導入後のレポートにのみ存在する（過去レポートはバッジなし） */}
            {analysisTier === 'deep' && (
              <span className="text-xs font-medium rounded-full px-2 py-0.5 bg-[var(--purple-l)] text-[var(--purple)]">
                ディープ分析
              </span>
            )}
            {analysisTier === 'standard' && (
              <span className="text-xs font-medium rounded-full px-2 py-0.5 bg-gray-100 text-gray-600">
                通常分析
              </span>
            )}
            {/* 評価モード・エンジンバージョン（旧分析は「標準 · v2.0」に正規化） */}
            <span className="engine-badge" title="この分析に使われた評価モードとエンジンバージョン">
              {engineInfo.label}
            </span>
          </div>
          <div className="w-28" />
        </div>
      </header>

      <main className="max-w-4xl mx-auto px-4 py-8 space-y-6">
        {/* 本文（セッション情報〜強み・改善点）。サンプルレポートと共用 */}
        <ReportBody session={session} />

        {/* Actions */}
        <div className="card space-y-4">
          <h2 className="text-lg font-bold text-gray-900">アクション</h2>

          {/* PDF download */}
          <button
            onClick={handleDownloadPdf}
            disabled={pdfLoading}
            className="btn-primary w-full py-3 flex items-center justify-center gap-2"
          >
            {pdfLoading ? '生成中...' : 'PDFをダウンロード'}
          </button>

          {/* 逐語録 Word ダウンロード（逐語録保存機能導入後の分析のみ） */}
          {session.has_transcript && (
            <div>
              <button
                onClick={handleDownloadTranscript}
                disabled={docxLoading}
                className="btn-secondary w-full py-3 flex items-center justify-center gap-2"
              >
                {docxLoading ? '生成中...' : '📄 逐語録をダウンロード（Word）'}
              </button>
              <p className="text-xs text-gray-500 mt-1">
                AIによる自動文字起こしのため誤りを含む場合があります。ご自身で編集できる素材としてご活用ください。
              </p>
            </div>
          )}

          {/* Mentor coaching CTA */}
          <div className="border border-[var(--teal-l)] rounded-lg p-4 bg-[var(--teal-l)]">
            <p className="font-semibold text-gray-900 mb-1">
              📋 このレポートをメンターコーチングで活用しませんか？
            </p>
            <p className="text-sm text-gray-600 mb-3">
              レポートをもとにメンターコーチと対話することで、
              気づきをより深く実践に繋げることができます。
            </p>
            <Link
              href="/mentors"
              className="btn-secondary w-full py-2 text-center block text-sm"
            >
              メンターコーチを探す →
            </Link>
          </div>

          {/* Feedback */}
          <Link
            href={`/feedback/${id}`}
            className="btn-secondary w-full py-3 text-center block"
          >
            フィードバックを送る（クーポンがもらえる）
          </Link>

        </div>
      </main>
    </div>
  )
}
