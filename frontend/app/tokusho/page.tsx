import Link from 'next/link'
import { SUPPORT_EMAIL, SUPPORT_MAILTO } from '@/lib/contact'
import { fetchPackOffer, fetchPassOnSale, PackOffer, PassOnSale, yen } from '@/lib/offers'
import {
  passTokushoPriceLine, PASS_TOKUSHO_CANCEL, PASS_TOKUSHO_DELIVERY, PASS_TOKUSHO_NOTE,
} from '@/lib/passTerms'

// 販売価格と90日パスの記載は、バックエンドの設定値から表示する
// (実売価格・販売状況と食い違わないよう、開くたびに取り直す。パスの記載は販売中だけ出す)
export const dynamic = 'force-dynamic'

const PRICE_HEADING = '各商品ページに表示された価格（消費税込み）'

function priceText(packs: PackOffer[] | null, pass: PassOnSale | null): string {
  // 価格を取得できなかったときは、金額の列挙を出さない(古い金額を出さないため)
  if (!packs || packs.length === 0) return PRICE_HEADING
  const lines = [PRICE_HEADING, ...packs.map(p => `・${p.credits}回分クレジット：${yen(p.price_jpy)}`)]
  if (pass) lines.push(passTokushoPriceLine(pass))
  return lines.join('\n')
}

export default async function TokushoPage() {
  const [packs, pass] = await Promise.all([
    fetchPackOffer().then(res => res.packs).catch(() => null),
    fetchPassOnSale(),
  ])

  return (
    <div className="min-h-screen bg-gray-50">
      <header className="bg-white border-b border-gray-200">
        <div className="max-w-3xl mx-auto px-4 py-4 flex items-center gap-3">
          <Link href="/" className="flex items-center gap-2">
            <div className="w-8 h-8 bg-[var(--purple)] rounded-lg flex items-center justify-center">
              <span className="text-white text-sm font-bold">C</span>
            </div>
            <span className="font-bold text-gray-900">Coachmark</span>
          </Link>
        </div>
      </header>

      <main className="max-w-3xl mx-auto px-4 py-12">
        <h1 className="text-2xl font-bold text-gray-900 mb-8">特定商取引法に基づく表記</h1>

        <div className="bg-white rounded-xl shadow-sm overflow-hidden">
          <table className="w-full text-sm">
            <tbody className="divide-y divide-gray-100">
              {[
                { label: '販売事業者名', value: 'SODEKO' },
                { label: '代表者名', value: '袖川航平' },
                { label: '所在地', value: '東京都中野区弥生町3-9-4' },
                { label: '電話番号', value: '090-8432-2182' },
                { label: 'メールアドレス', value: SUPPORT_EMAIL },
                { label: 'サービス名', value: 'Coachmark' },
                {
                  label: '販売価格',
                  value: priceText(packs, pass),
                },
                {
                  label: '支払方法',
                  value: 'クレジットカード（Stripe決済）\nVisa / Mastercard / American Express / JCB',
                },
                {
                  label: '支払時期',
                  value: '購入手続き完了時に即時決済',
                },
                {
                  label: 'サービス提供時期',
                  value: '決済完了後、即時にクレジットが付与されます' + (pass ? `。${PASS_TOKUSHO_DELIVERY}` : ''),
                },
                {
                  label: 'キャンセル・返品について',
                  value: 'デジタルコンテンツの性質上、購入完了後のキャンセル・返金はお受けできません。ただし、システム障害等により当社の責に帰すべき事由でサービスが提供できない場合はこの限りではありません。'
                    + (pass ? PASS_TOKUSHO_CANCEL : ''),
                },
                {
                  label: '動作環境',
                  value: '最新バージョンのGoogle Chrome / Safari / Firefox / Microsoft Edge（インターネット接続環境が必要です）',
                },
                {
                  label: '特記事項',
                  value: '本サービスはAIによる自動分析であり、ICF（国際コーチング連盟）の公式審査・認定とは一切関係ありません。分析結果はご参考情報としてお取り扱いください。'
                    + (pass ? PASS_TOKUSHO_NOTE : ''),
                },
              ].map(({ label, value }) => (
                <tr key={label}>
                  <th className="text-left px-6 py-4 text-gray-500 font-medium bg-gray-50 w-40 align-top shrink-0">
                    {label}
                  </th>
                  <td className="px-6 py-4 text-gray-800 whitespace-pre-line">
                    {value === SUPPORT_EMAIL ? (
                      <a href={SUPPORT_MAILTO} className="text-[var(--purple)] hover:underline">
                        {value}
                      </a>
                    ) : (
                      value
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <p className="text-center text-sm text-gray-400 mt-8">
          <Link href="/" className="underline hover:text-gray-600">
            トップページに戻る
          </Link>
        </p>
      </main>
    </div>
  )
}
