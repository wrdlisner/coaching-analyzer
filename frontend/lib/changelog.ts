export type ChangeType = 'new' | 'fix' | 'improve'

// 切り替えが済むまで出さない項目の条件(バックエンドの設定値で決まる)
//   pack_revised: クレジットパックの新価格が適用されている(PACK_PRICING_EFFECTIVE_AT)
//   pass_on_sale: 90日パスを販売している(PASS_SALES_ENABLED)
export type ChangeCondition = 'pack_revised' | 'pass_on_sale'

export interface ChangeEntry {
  date: string
  version?: string
  changes: { type: ChangeType; text: string; when?: ChangeCondition }[]
}

// 条件つきの項目を、いま満たしている条件だけに絞る。項目が無くなった日付は丸ごと外す
export function visibleChangelog(met: Record<ChangeCondition, boolean>): ChangeEntry[] {
  return changelog
    .map(entry => ({ ...entry, changes: entry.changes.filter(c => !c.when || met[c.when]) }))
    .filter(entry => entry.changes.length > 0)
}

export const changelog: ChangeEntry[] = [
  {
    date: '2026-12-25',
    changes: [
      { type: 'improve', text: '分析エンジンを v2.2 に更新。コーチが決まった形の質問をしたかどうかではなく、対話の中で合意や障害の検討が実際に行われたかで評価するように改善。クライアントが自分から述べたことをコーチが受けて扱った場合も評価されます' },
      { type: 'improve', text: 'v2.2 以降のスコアは、それ以前の分析とは評価の基準が異なるため、単純には比較できません（スコア推移のグラフには切り替わりの位置に点線が表示されます）' },
      { type: 'improve', text: '「前回からの変化」の比較を、直前の分析1件との比較に限定。分析に渡していない回数・期間の傾向（「毎回」「以前から」など）を断定しないように改善' },
      { type: 'improve', text: 'レポートに氏名が残らないよう、伏字の処理を強化（今後の分析から反映されます）' },
      { type: 'fix', text: 'PDFレポートのMCC参考水準が、正しく表示されない不具合を修正（今後の分析から反映されます）' },
      { type: 'fix', text: 'PDFレポートのコンピテンシー3〜8で「根拠となる発言」が空欄になる不具合を修正。観察されなかった項目と、その理由も表示するように変更（今後の分析から反映されます）' },
      { type: 'fix', text: 'PDFレポートで、番号だけが行の端に離れて表示される・字間が大きく開くなど、文章の折り返しの乱れを修正' },
    ],
  },
  {
    // 発売日。価格の切り替え・パスの発売が済むまで、それぞれの行は出ない(when)。
    // 発売日が変わったら date を直すこと
    date: '2026-12-03',
    changes: [
      { type: 'new', when: 'pass_on_sale', text: '「ICF試験対策 90日パス」を追加。90日間、分析40回分まで定額で利用できます（通常分析は1回分、ディープ分析は2回分を消費）。パスの利用中は、お持ちのクレジットは消費されません' },
      { type: 'improve', when: 'pack_revised', text: 'クレジットパックの価格を改定（3回パック ¥1,400、10回パック ¥4,500。1回分は ¥500 のまま）。購入済みのクレジットはそのままお使いいただけます' },
    ],
  },
  {
    // 録音の準備ガイドを公開したら(NEXT_PUBLIC_RECORDING_GUIDE_ENABLED=true)、
    // 「録音の準備ガイドを追加（/guide/recording）」の1行をここに足す
    date: '2026-11-27',
    changes: [
      { type: 'new', text: 'はじめての方向けに、ダッシュボードに「はじめての分析まで、3ステップ」の案内を追加' },
      { type: 'new', text: 'サンプルレポートを追加（/sample-report）。架空のセッションを分析したレポートを、登録前に確認できます' },
      { type: 'improve', text: 'アップロードの進み具合を実際の送信量で表示するように変更。分析中は「音声変換・文字起こし・AI分析」のどの段階かを表示' },
      { type: 'new', text: 'ダッシュボードに分析の状況を表示。アップロードが終われば、ページを閉じても分析は続き、完了・失敗をダッシュボードで確認できます' },
      { type: 'new', text: '分析の完了・失敗をメールでお知らせ。アップロード後にページを閉じても、結果が出たことに気づけます' },
      { type: 'improve', text: '分析やアップロードが失敗したときに、理由と次の手順を表示するように変更。「不具合を報告する」ボタンを追加' },
      { type: 'improve', text: 'ディープ分析の安定性を向上（AIの分析結果を受け取れなかった場合に自動でやり直すように変更）' },
      { type: 'fix', text: '分析が長時間止まった場合に、自動で中断してクレジットを返却するように修正（ディープ分析は2クレジットを返却）' },
      { type: 'fix', text: '確認事項のチェックが一部足りなくても次へ進めてしまう問題を修正' },
      { type: 'new', text: 'アカウント設定に「ご案内メールを受け取る」の切り替えを追加' },
      { type: 'improve', text: '利用規約に、メールでのご連絡についての項目（第8条）を追加' },
    ],
  },
  {
    date: '2026-10-17',
    changes: [
      { type: 'new', text: 'Googleアカウントでのログイン・新規登録に対応（ログイン画面・新規登録画面の「Google で続ける」）' },
      { type: 'new', text: 'アカウント設定に「ログイン方法」を追加（Googleアカウントの連携・解除、パスワードの設定）' },
      { type: 'improve', text: '画面右上の項目を「☰ メニュー」にまとめ、スマートフォンでも見やすく改善。アカウント設定をメニューから開けるように変更' },
      { type: 'improve', text: 'ログイン時にメールアドレスの大文字・小文字を区別しないように改善' },
    ],
  },
  {
    date: '2026-06-12',
    changes: [
      { type: 'new', text: '分析プラン「ディープ分析」を追加（上位AIモデルによる深掘り分析・2クレジット）。レポート画面に分析プランのバッジを表示' },
      { type: 'improve', text: 'トップページに2つの分析プランの比較セクションを追加（同じセッションを両プランで分析した実例つき）。分析画面にプランの使い分けの目安を表示' },
      { type: 'improve', text: '通常分析のAIモデルを最新版に更新（分析精度が向上）' },
      { type: 'improve', text: 'ICF資格判定の表示文言を見直し（「参考水準を満たしています／あと少し／要練習」）' },
      { type: 'new', text: '分析エラー・中断時にクレジットを自動返金（履歴に「返金（分析エラー）」と表示）' },
      { type: 'improve', text: 'パスワードリセットの安全性を向上（リセットリンクの管理方法を見直し）' },
      { type: 'improve', text: '新規登録時のパスワードを8文字以上必須に変更' },
      { type: 'improve', text: 'メンタープロフィール写真をアップロード時に自動最適化（一覧の表示速度向上）' },
      { type: 'improve', text: '決済処理とクーポン適用の安定性を向上' },
      { type: 'fix', text: '公開日時の設定によってお知らせが表示されないことがある問題を修正' },
      { type: 'fix', text: '保存期間（180日）を過ぎた分析データの自動削除処理を修正' },
    ],
  },
  {
    date: '2026-05-14',
    changes: [
      { type: 'new', text: 'アップデート履歴ページを追加（/updates）' },
    ],
  },
  {
    date: '2026-05-09',
    changes: [
      { type: 'fix', text: '旧RailwayドメインからのアクセスをCoachmarkドメインへ自動リダイレクト' },
      { type: 'fix', text: 'PDFのスコア端数表示を統一し、ファイル名に分析日付を追加' },
    ],
  },
  {
    date: '2026-05-08',
    changes: [
      { type: 'improve', text: 'サービス名をCoachingAnalyzerからCoachmarkに変更' },
      { type: 'new', text: '利用規約ページを追加（/terms）' },
      { type: 'fix', text: 'メール送信をResend公式SDKに切り替え（Cloudflareブロック回避）' },
    ],
  },
  {
    date: '2026-05-07',
    changes: [
      { type: 'new', text: 'パスワードリセット機能を追加（メールでのリセットリンク送信）' },
      { type: 'new', text: '管理者画面にクレジット購入履歴タブを追加' },
    ],
  },
  {
    date: '2026-05-06',
    changes: [
      { type: 'new', text: 'メンターセッション時間・料金フィールドを追加' },
      { type: 'improve', text: 'メンターガイドをダッシュボードからメンター一覧ページへ移動' },
      { type: 'fix', text: 'メンター一覧の自己紹介文を全文表示に変更' },
      { type: 'fix', text: 'プロフィール写真をBase64形式でDB保存する方式に変更' },
    ],
  },
]

export const typeLabel: Record<ChangeType, string> = {
  new: '新機能',
  fix: '修正',
  improve: '改善',
}

export const typeStyle: Record<ChangeType, string> = {
  new: 'bg-[var(--purple-l)] text-[var(--purple)]',
  fix: 'bg-red-100 text-red-600',
  improve: 'bg-green-100 text-green-700',
}
