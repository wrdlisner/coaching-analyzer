// 公開の準備が済むまで画面に出さないもののスイッチ(GOOGLE_LOGIN_ENABLED と同じ考え方)

// 録音の準備ガイド(/guide/recording)へのリンクを出すか。
// 掲載文の確認が済んでから、本番の環境変数で true にする
export const RECORDING_GUIDE_ENABLED = process.env.NEXT_PUBLIC_RECORDING_GUIDE_ENABLED === 'true'
export const RECORDING_GUIDE_PATH = '/guide/recording'

// サンプルレポート(/sample-report)へのリンクを出すか。
// ページは常にあり、リンクだけを止められる(本番の環境変数で false にすると出さない)
export const SAMPLE_REPORT_ENABLED = process.env.NEXT_PUBLIC_SAMPLE_REPORT_ENABLED !== 'false'
export const SAMPLE_REPORT_PATH = '/sample-report'
