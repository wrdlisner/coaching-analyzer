'use client'

import { Suspense, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { emailPrefs } from '@/lib/api'

// ご案内メールの配信停止(ログイン不要)。メールの末尾のリンクから開く。
// ページを開いただけでは止めず、ボタンを1回押したときに止める
// (リンクを自動で先読みするメールソフトで、意図せず止まらないようにするため)

type State = 'idle' | 'sending' | 'done' | 'error'

function UnsubscribeContent() {
  const searchParams = useSearchParams()
  const u = searchParams.get('u') || ''
  const sig = searchParams.get('sig') || ''
  const [state, setState] = useState<State>('idle')
  const [errorMessage, setErrorMessage] = useState('')

  const handleUnsubscribe = async () => {
    setState('sending')
    try {
      await emailPrefs.unsubscribe(u, sig)
      setState('done')
    } catch (err: unknown) {
      setErrorMessage(err instanceof Error ? err.message : '配信を停止できませんでした。時間をおいてもう一度お試しください。')
      setState('error')
    }
  }

  if (!u || !sig) {
    return (
      <>
        <h1 className="text-xl font-bold text-gray-900 mb-3">配信停止</h1>
        <p className="text-sm text-gray-700 leading-relaxed">
          リンクが正しくありません。メールの末尾にある配信停止のリンクを、もう一度開いてください。
        </p>
        <p className="text-sm text-gray-700 leading-relaxed mt-3">
          ログインできる方は、ダッシュボードのメニュー「アカウント設定」からも停止できます。
        </p>
      </>
    )
  }

  if (state === 'done') {
    return (
      <>
        <h1 className="text-xl font-bold text-gray-900 mb-3">配信を停止しました</h1>
        <p className="text-sm text-gray-700 leading-relaxed" role="status">
          ご案内メールの配信を停止しました。分析完了などのお知らせは引き続き届きます。
        </p>
        <p className="text-xs text-gray-500 leading-relaxed mt-4">
          もう一度受け取りたいときは、ダッシュボードのメニュー「アカウント設定」から変更できます。
        </p>
      </>
    )
  }

  return (
    <>
      <h1 className="text-xl font-bold text-gray-900 mb-3">ご案内メールの配信停止</h1>
      <p className="text-sm text-gray-700 leading-relaxed">
        Coachmarkからのご案内メール（使い方のご案内など）の配信を停止します。
        分析完了などのお知らせは、停止後も届きます。
      </p>
      {state === 'error' && (
        <p className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700" role="alert">
          {errorMessage}
        </p>
      )}
      <button
        onClick={handleUnsubscribe}
        disabled={state === 'sending'}
        className="btn-primary w-full py-3 mt-6 disabled:opacity-50"
      >
        {state === 'sending' ? '停止しています...' : '配信を停止する'}
      </button>
    </>
  )
}

export default function UnsubscribePage() {
  return (
    <div className="min-h-screen bg-gray-50">
      <header className="border-b border-gray-200 bg-white">
        <div className="max-w-xl mx-auto px-4 py-4">
          <Link href="/" className="inline-flex items-center gap-2">
            <div className="w-8 h-8 bg-[var(--purple)] rounded-lg flex items-center justify-center">
              <span className="text-white text-sm font-bold">C</span>
            </div>
            <span className="font-bold text-gray-900">Coachmark</span>
          </Link>
        </div>
      </header>
      <main className="max-w-xl mx-auto px-4 py-10">
        <div className="card">
          <Suspense fallback={<p className="text-sm text-gray-500">読み込み中...</p>}>
            <UnsubscribeContent />
          </Suspense>
        </div>
      </main>
    </div>
  )
}
