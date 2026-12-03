'use client'

import { PackKey } from '@/lib/offers'
import { PackOption } from './constants'

// クレジット購入プラン（3枚グリッド）。モーダルの開閉は親が管理
// packs: 販売中のパック(APIから取得)。null = 取得中、[] = 取得できなかった
export default function CreditPurchaseCard({ packs, onSelect, note }: {
  packs: PackOption[] | null
  onSelect: (pack: PackKey) => void
  note?: string
}) {
  return (
    <div className="ds-card" style={{ marginBottom: '0.75rem' }}>
      <h2 style={{ fontSize: 14, fontWeight: 700, color: 'var(--txt)', marginBottom: note ? 4 : 12, marginTop: 0 }}>クレジットを購入</h2>
      {note && <p style={{ fontSize: 12, color: 'var(--txt3)', margin: '0 0 12px' }}>{note}</p>}
      {packs === null && (
        <p style={{ fontSize: 12, color: 'var(--txt3)', margin: 0 }}>価格を読み込んでいます...</p>
      )}
      {packs !== null && packs.length === 0 && (
        <p style={{ fontSize: 12, color: 'var(--coral)', margin: 0 }}>
          価格を取得できませんでした。時間をおいてページを再読み込みしてください。
        </p>
      )}
      <div className="credit-plans">
        {(packs ?? []).map(opt => (
          <button
            key={opt.pack}
            className={`plan${opt.pack === '3' ? ' featured' : ''}`}
            onClick={() => onSelect(opt.pack)}
          >
            <span className="plan-label">{opt.label}</span>
            <span className="plan-price">{opt.price}</span>
            <span className="plan-credits">{opt.credits}クレジット</span>
            {opt.save && <span className="plan-save">{opt.save}</span>}
          </button>
        ))}
      </div>
    </div>
  )
}
