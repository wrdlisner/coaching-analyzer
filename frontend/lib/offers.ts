// 販売中の商品と価格。金額・条件はバックエンドの設定値(backend/pricing.py)が正で、
// 画面には直書きせず、必ずここから取った値を表示する。
// ログイン不要のAPIなので、サーバー側で描画するページ(特商法・利用規約など)からも呼べる。

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'
const TIMEOUT_MS = 5000

export type PackKey = '1' | '3' | '10'

export interface PackOffer {
  pack: PackKey
  credits: number
  price_jpy: number
  // 1回分を同じ回数だけ買った場合との差額(0 のときは表示しない)
  save_jpy: number
}

export interface PackOfferResponse {
  // 改定後の価格が適用されているか
  revised: boolean
  packs: PackOffer[]
}

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(TIMEOUT_MS),
  })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return res.json() as Promise<T>
}

export function fetchPackOffer(): Promise<PackOfferResponse> {
  return getJson<PackOfferResponse>('/api/payments/pack-offer')
}

// ¥1,400 の形にする(サーバー側でも同じ結果になるよう、ロケールに頼らない)
export function yen(amount: number): string {
  return `¥${String(Math.round(amount)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')}`
}
