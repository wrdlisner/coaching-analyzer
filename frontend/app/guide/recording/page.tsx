import Link from 'next/link'
import { notFound } from 'next/navigation'
import { ANALYSIS_EMAILS_ANNOUNCED, RECORDING_GUIDE_ENABLED } from '@/lib/features'

export const metadata = {
  title: '録音の準備ガイド | Coachmark',
  description: 'はじめての分析に必要な録音ファイルの用意、クライアントの同意、アップロードから結果までの流れ',
}

// 録音の準備ガイド(ログイン不要)。
// 掲載文の確認が済むまで公開しない: NEXT_PUBLIC_RECORDING_GUIDE_ENABLED が true でなければ 404 を返す
// (リンクも同じスイッチで出し分けている)。
//
// 書いてある条件は、次の実装と一致させること(変えたらここも直す):
//   形式・上限 …… backend/routers/analyze.py(.mp3 / .mp4 / .m4a、MAX_UPLOAD_BYTES = 500MB)
//   データの扱い … /data-policy(音声は分析後すぐ削除、文字起こしとレポートは180日で削除、
//                  外部サービスはAssemblyAIとAnthropicで、どちらも学習に使わない)
//   対面・電話の録音は案内に入れない(2026-11-27 決定)
//   同意 ………… /terms(クライアントへの事前の告知と同意が必須)

function Section({ id, number, title, children }: {
  id: string
  number: number
  title: string
  children: React.ReactNode
}) {
  return (
    <section id={id} className="card scroll-mt-20">
      <h2 className="text-lg font-bold text-gray-900 mb-4 flex items-center gap-3">
        <span className="shrink-0 w-7 h-7 rounded-full bg-[var(--purple-l)] text-[var(--purple)] text-sm font-bold flex items-center justify-center">
          {number}
        </span>
        {title}
      </h2>
      <div className="space-y-4 text-sm text-gray-700 leading-relaxed">{children}</div>
    </section>
  )
}

function Bullets({ items }: { items: React.ReactNode[] }) {
  return (
    <ul className="space-y-2">
      {items.map((item, i) => (
        <li key={i} className="flex items-start gap-2">
          <span className="shrink-0 mt-[0.6em] w-1.5 h-1.5 rounded-full bg-[var(--purple-m)]" />
          <span>{item}</span>
        </li>
      ))}
    </ul>
  )
}

export default function RecordingGuidePage() {
  if (!RECORDING_GUIDE_ENABLED) notFound()

  return (
    <div className="min-h-screen bg-gray-50">
      <header className="border-b border-gray-200 bg-white/80 backdrop-blur-sm sticky top-0 z-10">
        <div className="max-w-3xl mx-auto px-4 py-4 flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2">
            <div className="w-8 h-8 bg-[var(--purple)] rounded-lg flex items-center justify-center">
              <span className="text-white text-sm font-bold">C</span>
            </div>
            <span className="font-bold text-gray-900">Coachmark</span>
          </Link>
          <Link href="/dashboard" className="text-sm text-gray-500 hover:text-gray-700">
            ダッシュボードへ →
          </Link>
        </div>
      </header>

      <main className="max-w-3xl mx-auto px-4 py-10 space-y-6">
        <div>
          <h1 className="text-2xl sm:text-3xl font-bold text-gray-900 mb-2">録音の準備ガイド</h1>
          <p className="text-sm text-gray-600">
            はじめての分析に必要なのは、セッションの録音が1本だけです。
          </p>
        </div>

        <Section id="files" number={1} title="使えるファイル">
          <Bullets
            items={[
              '形式: mp3、m4a、mp4',
              '大きさ: 500MBまで',
              '1回の分析につき、1セッション分のファイルを1つ',
              '動画（mp4）も使えますが、音声のみのファイル（m4a・mp3）のほうが小さく、アップロードが速く確実です',
            ]}
          />
        </Section>

        <Section id="consent" number={2} title="クライアントの同意">
          <p>
            録音することと、AIの分析ツールで振り返りに使うことを、事前にクライアントへ伝えて同意を得てください（
            <Link href="/terms" className="text-[var(--purple)] underline">利用規約</Link>
            で必須としています）。
          </p>
          <div>
            <p className="font-semibold text-gray-900 mb-2">伝え方の例</p>
            <blockquote className="border-l-4 border-[var(--purple-l)] bg-gray-50 rounded-r-lg px-4 py-3 text-gray-700">
              「セッションの質を高めるために、今日のセッションを録音させてください。録音は、AIの分析ツールで私自身の関わり方を振り返る目的だけに使います。文字起こしとAIによる分析には外部のサービスを使いますが、音声は分析が終わるとすぐ削除され、AIの学習に使われることはありません。文字に起こした記録も、分析の目的以外には使われず、180日で削除されます。録音しないほうがよければ、遠慮なくおっしゃってください。」
            </blockquote>
          </div>
          <div>
            <p className="font-semibold text-gray-900 mb-2">データの扱い</p>
            <Bullets
              items={[
                '音声ファイルは分析が終わるとすぐ削除します',
                '文字起こしとレポートは180日後に自動で削除します',
                '文字起こしとAI分析には外部のサービス（AssemblyAI、Anthropic）を使います。どちらも、送られたデータをAIの学習に使いません',
                '会話に出てくる名前や連絡先などを、分析以外の目的で取り出したり使ったりすることはありません',
                <>
                  詳しくは
                  <Link href="/data-policy" className="text-[var(--purple)] underline">データの取り扱いについて</Link>
                </>,
              ]}
            />
          </div>
        </Section>

        <Section id="how-to-record" number={3} title="録音の方法">
          <dl className="space-y-4">
            <div>
              <dt className="font-semibold text-gray-900">Zoom（パソコンに録画）</dt>
              <dd className="mt-1">
                録画を止めてミーティングを終えると、保存先のフォルダに動画（mp4）と音声のみ（m4a）のファイルができます。音声のみのファイルをアップロードしてください。
              </dd>
            </div>
            <div>
              <dt className="font-semibold text-gray-900">Zoom（クラウドに録画）</dt>
              <dd className="mt-1">Zoomのレコーディング一覧から、音声ファイルをダウンロードしてください。</dd>
            </div>
            <div>
              <dt className="font-semibold text-gray-900">そのほかのオンライン会議ツール</dt>
              <dd className="mt-1">録画したファイル（mp4）をそのままアップロードできます。</dd>
            </div>
          </dl>
        </Section>

        <Section id="flow" number={4} title="アップロードから結果まで">
          <ol className="space-y-2 list-decimal pl-5">
            <li>ダッシュボードの「分析を始める」からファイルを選びます</li>
            <li>アップロードが終わったら、ページを閉じても大丈夫です</li>
            <li>
              {ANALYSIS_EMAILS_ANNOUNCED
                ? '分析が完了するとメールが届きます。レポートはダッシュボードからいつでも見られます'
                : '分析が完了すると、ダッシュボードにレポートが表示されます。レポートはいつでも見られます'}
            </li>
          </ol>
        </Section>

        <Section id="troubleshooting" number={5} title="うまくいかないとき">
          <dl className="space-y-4">
            <div>
              <dt className="font-semibold text-gray-900">アップロードが進まない、途中で切れる</dt>
              <dd className="mt-1">
                音声のみのファイルでお試しください。通信が安定した場所でのアップロードをおすすめします。
              </dd>
            </div>
            <div>
              <dt className="font-semibold text-gray-900">エラーが表示された</dt>
              <dd className="mt-1">消費したクレジットは自動で返却されます。もう一度アップロードしてください。</dd>
            </div>
            <div>
              <dt className="font-semibold text-gray-900">解決しないとき</dt>
              <dd className="mt-1">
                エラー表示の下の「不具合を報告する」を押すか、
                <Link href="/terms" className="text-[var(--purple)] underline">利用規約</Link>
                に記載の連絡先までお問い合わせください。
              </dd>
            </div>
          </dl>
        </Section>

        <div className="card text-center">
          <p className="text-sm text-gray-600 mb-4">録音の用意ができたら、アップロードに進みます。</p>
          <Link href="/analyze" className="btn-primary inline-block px-8 py-3">
            分析を始める
          </Link>
          <p className="text-xs text-gray-500 mt-3">
            まだ登録していない方は
            <Link href="/register" className="text-[var(--purple)] underline ml-1">無料登録</Link>
          </p>
        </div>
      </main>

      <footer className="border-t border-gray-200 bg-white mt-6">
        <div className="max-w-3xl mx-auto px-4 py-8 text-center text-sm text-gray-500">
          <p className="flex items-center justify-center gap-4 flex-wrap">
            <Link href="/terms" className="underline hover:text-gray-700">利用規約</Link>
            <Link href="/data-policy" className="underline hover:text-gray-700">データの取り扱いについて</Link>
            <Link href="/tokusho" className="underline hover:text-gray-700">特定商取引法に基づく表記</Link>
            <Link href="/updates" className="underline hover:text-gray-700">アップデート情報</Link>
          </p>
          <p className="mt-2">© 2025 Coachmark</p>
        </div>
      </footer>
    </div>
  )
}
