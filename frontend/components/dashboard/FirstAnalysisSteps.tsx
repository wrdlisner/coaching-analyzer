import Link from 'next/link'
import {
  RECORDING_GUIDE_ENABLED, RECORDING_GUIDE_PATH, SAMPLE_REPORT_ENABLED, SAMPLE_REPORT_PATH,
} from '@/lib/features'
import { SIGNUP_BONUS_CREDITS } from './constants'

// まだ一度も分析が完了していない人に出す「はじめての分析まで、3ステップ」の案内。
// 出す・出さないの判定は呼び出し側(ダッシュボード)で行う
export default function FirstAnalysisSteps({ credits, emailNotifications }: {
  credits: number
  // 完了・失敗メールを送る設定か(送らない間は「メールでお知らせします」と書かない)
  emailNotifications: boolean
}) {
  const linkStyle = { fontSize: 12, color: 'var(--purple)', fontWeight: 600, textDecoration: 'underline', textUnderlineOffset: 2 }

  const steps = [
    {
      title: '録音を用意する',
      body: 'クライアントの同意を得たセッションの録音を1本。mp3・m4a・mp4 に対応しています。',
      action: RECORDING_GUIDE_ENABLED
        ? <Link href={RECORDING_GUIDE_PATH} style={linkStyle}>録音の準備ガイドを見る</Link>
        : null,
    },
    {
      title: 'アップロードする',
      body: 'ファイルを選んで開始するだけ。アップロードが終われば、ページを閉じても大丈夫です。',
      action: (
        <Link href="/analyze" className="btn-create" style={{ display: 'inline-block', textDecoration: 'none' }}>
          分析を始める
        </Link>
      ),
    },
    {
      title: 'レポートを受け取る',
      body: emailNotifications
        ? '完了したらメールでお知らせします。8つのコンピテンシーのスコア、強みと改善点、次に試せる改善提案が届きます。'
        : '結果はダッシュボードから確認できます。8つのコンピテンシーのスコア、強みと改善点、次に試せる改善提案が分かります。',
      action: SAMPLE_REPORT_ENABLED
        ? <Link href={SAMPLE_REPORT_PATH} style={linkStyle}>サンプルレポートを見る</Link>
        : null,
    },
  ]

  return (
    <section className="ds-card" style={{ marginBottom: '1.25rem' }} aria-labelledby="first-steps-heading">
      <h2 id="first-steps-heading" style={{ fontSize: 16, fontWeight: 700, color: 'var(--txt)', margin: 0 }}>
        はじめての分析まで、3ステップ
      </h2>
      {credits >= 1 && (
        <p style={{ fontSize: 13, color: 'var(--txt2)', margin: '6px 0 0' }}>
          登録特典の{SIGNUP_BONUS_CREDITS}クレジットで、通常分析を{SIGNUP_BONUS_CREDITS}回試せます。
        </p>
      )}
      <ol style={{
        listStyle: 'none', padding: 0, margin: '16px 0 0',
        display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: 12,
      }}>
        {steps.map((s, i) => (
          <li
            key={s.title}
            style={{
              background: 'var(--surface2)', border: '0.5px solid var(--border)', borderRadius: 'var(--rs)',
              padding: '14px 14px 16px', display: 'flex', flexDirection: 'column', gap: 8,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span
                aria-hidden="true"
                style={{
                  width: 24, height: 24, borderRadius: '50%', flexShrink: 0,
                  background: 'var(--purple-l)', color: 'var(--purple)',
                  fontSize: 12, fontWeight: 700, display: 'flex', alignItems: 'center', justifyContent: 'center',
                }}
              >
                {i + 1}
              </span>
              <h3 style={{ fontSize: 14, fontWeight: 700, color: 'var(--txt)', margin: 0 }}>{s.title}</h3>
            </div>
            <p style={{ fontSize: 13, color: 'var(--txt2)', lineHeight: 1.7, margin: 0, flex: 1 }}>{s.body}</p>
            {s.action && <div>{s.action}</div>}
          </li>
        ))}
      </ol>
    </section>
  )
}
