'use client'

import { ActivePass } from '@/lib/api'

// 有効な90日パスがあるときの表示(ホーム。分析状況カードと3ステップ案内の下に置く)。
// パスの利用中は、残クレジットが少ないときの購入ブロックを出さず、代わりにこれを出す
export default function PassStatusCard({ pass }: { pass: ActivePass }) {
  const endsOn = new Date(pass.ends_at).toLocaleDateString('ja-JP', { year: 'numeric', month: 'long', day: 'numeric' })
  return (
    <div className="ds-card" style={{ marginBottom: '0.75rem', borderLeft: '3px solid var(--teal)' }} role="status">
      <p style={{ fontSize: 14, fontWeight: 700, color: 'var(--txt)', margin: 0 }}>
        90日パス利用中：残り{pass.days_left}日・あと{pass.analysis_remaining}回分
      </p>
      <p style={{ fontSize: 12, color: 'var(--txt3)', margin: '4px 0 0', lineHeight: 1.7 }}>
        {endsOn}まで。パスの利用中は、お持ちのクレジットは消費されません。
      </p>
    </div>
  )
}
