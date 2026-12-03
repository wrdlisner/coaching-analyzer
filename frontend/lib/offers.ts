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

// ---- 90日パス ----

export interface PassOffer {
  // 販売中か(バックエンドの PASS_SALES_ENABLED)。false の間は、ほかの項目はすべて null
  enabled: boolean
  name: string | null
  price_jpy: number | null
  days: number | null
  analysis_limit: number | null
  // 分析1回で消費する回数分
  standard_units: number | null
  deep_units: number | null
  // 先行価格で販売中か(「先行価格」の表記を出すかどうか)
  intro_price: boolean
}

// 販売中のパス(enabled が true で、条件がすべて入っているもの)
export interface PassOnSale {
  name: string
  price_jpy: number
  days: number
  analysis_limit: number
  standard_units: number
  deep_units: number
  intro_price: boolean
}

export function fetchPassOffer(): Promise<PassOffer> {
  return getJson<PassOffer>('/api/payments/pass-offer')
}

// 販売中でなければ null(このとき、パスの表示はどこにも出さない)
export function passOnSale(offer: PassOffer | null | undefined): PassOnSale | null {
  if (!offer || !offer.enabled) return null
  const { name, price_jpy, days, analysis_limit, standard_units, deep_units } = offer
  if (
    name == null || price_jpy == null || days == null || analysis_limit == null ||
    standard_units == null || deep_units == null
  ) return null
  return { name, price_jpy, days, analysis_limit, standard_units, deep_units, intro_price: offer.intro_price }
}

// 販売中のパスを取る。販売していない・取得できなかったときは null
export function fetchPassOnSale(): Promise<PassOnSale | null> {
  return fetchPassOffer().then(passOnSale).catch(() => null)
}
