'use client'

import { PassOnSale, yen } from '@/lib/offers'
import { passConfirmNotes } from '@/lib/passTerms'

// 90日パスの購入確認。必須文言(引き継ぎ書§7.3)を、購入ボタンの手前に表示する。
// クーポンはパスに使えないので、入力欄は出さない
export default function PassConfirmModal({ offer, onConfirm, onClose, loading, error }: {
  offer: PassOnSale
  onConfirm: () => void
  onClose: () => void
  loading: boolean
  error: string
}) {
  return (
    <div style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.4)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 50, padding: 16 }} onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="pass-confirm-title"
        style={{ background: 'var(--surface)', borderRadius: 'var(--r)', width: '100%', maxWidth: 420, maxHeight: '100%', overflowY: 'auto', boxShadow: '0 8px 32px rgba(0,0,0,0.16)' }}
        onClick={e => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '16px 20px', borderBottom: '0.5px solid var(--border)' }}>
          <span id="pass-confirm-title" style={{ fontWeight: 700, fontSize: 15, color: 'var(--txt)' }}>購入内容の確認</span>
          <button onClick={onClose} aria-label="閉じる" style={{ background: 'none', border: 'none', cursor: 'pointer', color: 'var(--txt3)', fontSize: 18 }}>×</button>
        </div>
        <div style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div style={{ background: 'var(--purple-l)', border: '0.5px solid var(--border)', borderRadius: 'var(--rs)', padding: '14px 16px', textAlign: 'center' }}>
            <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--txt2)', marginBottom: 4 }}>{offer.name}</div>
            <div style={{ fontSize: 24, fontWeight: 700, color: 'var(--purple)' }}>{yen(offer.price_jpy)}</div>
            <div style={{ fontSize: 11, color: 'var(--txt3)', marginTop: 4 }}>
              {offer.days}日間・{offer.analysis_limit}回分まで分析
            </div>
          </div>
          <ul style={{ margin: 0, padding: '0 0 0 18px', listStyle: 'disc', display: 'flex', flexDirection: 'column', gap: 6 }}>
            {passConfirmNotes(offer).map(note => (
              <li key={note} style={{ fontSize: 12, color: 'var(--txt2)', lineHeight: 1.7 }}>{note}</li>
            ))}
          </ul>
          {error && <p style={{ fontSize: 12, color: 'var(--coral)', margin: 0 }}>{error}</p>}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <button onClick={onConfirm} disabled={loading} className="btn-create" style={{ width: '100%', opacity: loading ? 0.6 : 1 }}>
              {loading ? '処理中...' : '決済へ進む'}
            </button>
            <button onClick={onClose} className="btn-cancel-sm" style={{ width: '100%' }}>キャンセル</button>
          </div>
        </div>
      </div>
    </div>
  )
}
