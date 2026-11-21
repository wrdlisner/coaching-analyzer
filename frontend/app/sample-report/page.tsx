import Link from 'next/link'
import ReportBody from '@/components/report/ReportBody'
import SampleReportCta from '@/components/report/SampleReportCta'
import { SAMPLE_SESSION } from '@/lib/sampleReport'
import { normalizeEngine } from '@/lib/format'

export const metadata = {
  title: 'サンプルレポート | Coachmark',
  description: '架空のコーチングセッションをCoachmarkで分析したレポートのサンプル',
}

// ログイン不要のサンプルレポート。
// 架空のセッションを通常分析で1回分析した結果(lib/sampleReport.ts)を表示するだけで、表示のたびに分析はしない
export default function SampleReportPage() {
  const engineInfo = normalizeEngine(SAMPLE_SESSION)

  return (
    <div className="min-h-screen bg-gray-50">
      <header className="bg-white border-b border-gray-200">
        <div className="max-w-4xl mx-auto px-4 py-4 flex items-center justify-between gap-3">
          <Link href="/" className="flex items-center gap-2 shrink-0">
            <div className="w-8 h-8 bg-[var(--purple)] rounded-lg flex items-center justify-center">
              <span className="text-white text-sm font-bold">C</span>
            </div>
            <span className="font-bold text-gray-900">Coachmark</span>
          </Link>
          <div className="flex items-center gap-2 flex-wrap justify-end">
            <h1 className="font-bold text-gray-900">サンプルレポート</h1>
            <span className="text-xs font-medium rounded-full px-2 py-0.5 bg-gray-100 text-gray-600">
              通常分析
            </span>
            <span className="engine-badge" title="この分析に使われた評価モードとエンジンバージョン">
              {engineInfo.label}
            </span>
          </div>
        </div>
      </header>

      <main className="max-w-4xl mx-auto px-4 py-8 space-y-6">
        <div className="rounded-lg border border-[var(--amber)] bg-[var(--amber-l)] px-4 py-3" role="note">
          <p className="text-sm font-semibold text-[var(--amber)]">
            これは架空のセッションを分析したサンプルです。実際のクライアントの録音ではありません。
          </p>
          <p className="text-sm text-gray-700 mt-1">
            題材は「部下に仕事を任せられないマネージャー」との約30分のセッションです。実際のレポートも、この画面と同じ構成で表示されます。
          </p>
        </div>

        <ReportBody session={SAMPLE_SESSION} analyzedAtLabel="サンプル" />

        <div className="card">
          <h2 className="text-lg font-bold text-gray-900 mb-2">実際のレポートでは</h2>
          <p className="text-sm text-gray-700 leading-relaxed">
            この画面の内容に加えて、コンピテンシーごとのコメントと改善提案をまとめたPDFと、逐語録（Word）をダウンロードできます。
          </p>
        </div>

        <SampleReportCta />

        <div className="text-xs text-gray-500 text-center leading-relaxed">
          <p>本ツールはAI（Claude）による自動評価です。ICF資格審査の代替ではありません。</p>
          <p className="mt-1">
            評価軸はICFコアコンピテンシー・PCCマーカー（© International Coaching Federation）の考え方を参考に独自に作成したものです。当社はICFと提携・公認関係にありません。
          </p>
        </div>
      </main>
    </div>
  )
}
