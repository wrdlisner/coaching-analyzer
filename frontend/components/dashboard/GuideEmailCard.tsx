'use client'

import { useState } from 'react'
import { auth, UserInfo } from '@/lib/api'

// アカウント設定「メールの受け取り」: ご案内メール(未分析の方へのご案内など)の受け取りを切り替える。
// 分析の完了・失敗のお知らせ、パスワード再設定などのメールには影響しない
export default function GuideEmailCard({ user, onUserUpdate }: {
  user: UserInfo
  onUserUpdate?: (user: UserInfo) => void
}) {
  const [enabled, setEnabled] = useState(user.guide_emails !== false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const handleToggle = async () => {
    const next = !enabled
    setBusy(true)
    setError('')
    try {
      const updated = await auth.updateProfile({ guide_emails: next })
      setEnabled(updated.guide_emails !== false)
      onUserUpdate?.(updated)
    } catch {
      setError('設定を保存できませんでした。時間をおいてもう一度お試しください。')
    } finally {
      setBusy(false)
    }
  }

  // 設定の項目を返さない応答(バックエンドが古い)のときは、切り替えを出さない
  if (user.guide_emails === undefined) return null

  return (
    <div className="ds-card" style={{ marginBottom: '0.75rem' }}>
      <h2 style={{ fontSize: 14, fontWeight: 700, color: 'var(--txt)', marginBottom: 12, marginTop: 0 }}>メールの受け取り</h2>
      <label style={{ display: 'flex', alignItems: 'flex-start', gap: 10, cursor: busy ? 'default' : 'pointer' }}>
        <input
          type="checkbox"
          checked={enabled}
          disabled={busy}
          onChange={handleToggle}
          style={{ width: 16, height: 16, marginTop: 2, flexShrink: 0, accentColor: 'var(--purple)' }}
        />
        <span>
          <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--txt)' }}>ご案内メールを受け取る</span>
          <span style={{ display: 'block', fontSize: 12, color: 'var(--txt2)', marginTop: 2, lineHeight: 1.7 }}>
            使い方のご案内などをお送りすることがあります。オフにしても、分析の完了・失敗のお知らせやパスワード再設定のメールは届きます。
          </span>
        </span>
      </label>
      {error && (
        <p role="alert" style={{ fontSize: 12, color: 'var(--coral)', margin: '10px 0 0' }}>{error}</p>
      )}
    </div>
  )
}
