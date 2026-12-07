// ダッシュボード共有の定数・小ユーティリティ

import { PackKey, PackOffer, yen } from '@/lib/offers'

export const REASON_LABELS: Record<string, string> = {
  analysis: '分析実行',
  feedback: 'フィードバック',
  bonus: '新規登録ボーナス',
  referral: '友達紹介ボーナス',
  purchase: 'クレジット購入',
  refund: '返金（分析エラー）',
  apology: 'お詫び',
}

export const ICF_LEVEL_LABELS: Record<string, string> = {
  none: '未設定', acc: 'ACC', pcc: 'PCC', mcc: 'MCC',
}

export function reasonBadgeClass(reason: string): string {
  if (reason === 'purchase') return 'reason-badge reason-buy'
  if (reason === 'bonus' || reason === 'referral' || reason === 'refund' || reason === 'apology') return 'reason-badge reason-bonus'
  if (reason === 'analysis') return 'reason-badge reason-use'
  return 'reason-badge reason-other'
}

export type PackOption = { pack: PackKey; label: string; price: string; credits: number; save?: string }

const PACK_LABELS: Record<PackKey, string> = { '1': '1回', '3': '3回パック', '10': '10回パック' }

// 購入画面に出すパック。金額はAPI(/api/payments/pack-offer)の値から作る(ここに金額を書かない)
export function toPackOptions(packs: PackOffer[]): PackOption[] {
  return packs.map(p => ({
    pack: p.pack,
    label: PACK_LABELS[p.pack] ?? `${p.credits}回パック`,
    price: yen(p.price_jpy),
    credits: p.credits,
    save: p.save_jpy > 0 ? `${yen(p.save_jpy)}お得` : undefined,
  }))
}

// 登録特典のクレジット数。backend/user_service.py の SIGNUP_BONUS_CREDITS と一致させること
// (3ステップ案内・サンプルレポートの文言に使う。通常分析は1回1クレジット)
export const SIGNUP_BONUS_CREDITS = 1

// TODO: 暫定閾値（引き継ぎ書§4）。残高がこの値以下のときだけホームに購入ブロックを表示
export const LOW_CREDIT_THRESHOLD = 3
