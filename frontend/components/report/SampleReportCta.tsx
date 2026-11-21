'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { getToken } from '@/lib/api'
import { SIGNUP_BONUS_CREDITS } from '@/components/dashboard/constants'

// サンプルレポートの下部の導線。未ログインなら登録へ、ログイン済みなら分析画面へ
export default function SampleReportCta() {
  const [loggedIn, setLoggedIn] = useState(false)

  useEffect(() => {
    setLoggedIn(!!getToken())
  }, [])

  return (
    <div className="card text-center">
      <h2 className="text-lg font-bold text-gray-900 mb-2">ご自身のセッションで試す</h2>
      <p className="text-sm text-gray-600 mb-4">
        {loggedIn
          ? '録音をアップロードすると、同じ形式のレポートが届きます。'
          : `登録すると${SIGNUP_BONUS_CREDITS}クレジットが付き、通常分析を${SIGNUP_BONUS_CREDITS}回試せます。`}
      </p>
      <Link
        href={loggedIn ? '/analyze' : '/register'}
        className="btn-primary inline-block px-8 py-3"
      >
        {loggedIn ? '分析を始める' : `無料で${SIGNUP_BONUS_CREDITS}回試す`}
      </Link>
    </div>
  )
}
