'use client'

import { ActivePass } from '@/lib/api'
import { PackKey, PassOnSale, yen } from '@/lib/offers'
import { PackOption } from './constants'

// クレジット購入プラン（3枚グリッド）。モーダルの開閉は親が管理
// packs: 販売中のパック(APIから取得)。null = 取得中、[] = 取得できなかった
// passOffer: 販売中の90日パス。販売していない間は null で、パスの枠は出さない
export default function CreditPurchaseCard({ packs, onSelect, note, passOffer, activePass, onSelectPass }: {
  packs: PackOption[] | null
  onSelect: (pack: PackKey) => void
  note?: string
  passOffer?: PassOnSale | null
  activePass?: ActivePass | null
  onSelectPass?: () => void
}) {
  return (
    <div className="ds-card" style={{ marginBottom: '0.75rem' }}>
      {passOffer && onSelectPass && (
        <div style={{ marginBottom: 16 }}>
          <h2 style={{ fontSize: 14, fontWeight: 700, color: 'var(--txt)', margin: '0 0 12px' }}>{passOffer.name}</h2>
          <button
            className="plan pass-plan"
            onClick={onSelectPass}
            disabled={!!activePass}
            aria-label={`${passOffer.name}を購入する`}
          >
            <span className="plan-price">{yen(passOffer.price_jpy)}</span>
            <span className="plan-label">{passOffer.days}日間・{passOffer.analysis_limit}回分まで分析</span>
            <span className="plan-credits">提出候補を回数を気にせず比べられます</span>
            {activePass && (
              <span className="plan-save">利用中（残り{activePass.days_left}日・あと{activePass.analysis_remaining}回分）</span>
            )}
          </button>
        </div>
      )}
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
