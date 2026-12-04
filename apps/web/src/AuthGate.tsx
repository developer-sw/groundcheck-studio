import { useEffect, useState, type PropsWithChildren } from 'react'
import { manager, oidcConfigured } from './auth'

export default function AuthGate({children}: PropsWithChildren) {
  const [state, setState] = useState<'loading'|'login'|'ready'>('loading')
  const [error, setError] = useState('')
  useEffect(() => {
    if (!manager) return
    const client = manager
    let active = true
    async function initialize() {
      if (window.location.pathname === '/auth/callback') {
        const user = await client.signinRedirectCallback()
        const project = typeof user.state === 'string' ? user.state : ''
        history.replaceState(null, '', project ? '/?project=' + encodeURIComponent(project) : '/')
      }
      const user = await client.getUser()
      if (active) setState(user && !user.expired ? 'ready' : 'login')
    }
    const expired = () => { if (active) setState('login') }
    client.events.addAccessTokenExpired(expired)
    initialize().catch(() => {
      if (active) { setError('로그인 응답을 확인할 수 없습니다. 다시 로그인하세요.'); setState('login') }
    })
    return () => { active = false; client.events.removeAccessTokenExpired(expired) }
  }, [])
  if (!oidcConfigured || state === 'ready') return <>{children}</>
  return <main className="auth-entry"><h1>GroundCheck Studio</h1>
    <p>{!manager ? 'OIDC 공급자 주소와 클라이언트 ID를 설정하세요.' : error || (state === 'loading' ? '로그인 상태를 확인하고 있습니다.' : '프로젝트를 열려면 로그인하세요.')}</p>
    {manager && state === 'login' && <button onClick={() => manager!.signinRedirect({
      state: new URLSearchParams(location.search).get('project') || '',
    }).catch(() => setError('로그인 공급자에 연결할 수 없습니다.'))}>로그인</button>}
  </main>
}
