import { UserManager, WebStorageStateStore } from 'oidc-client-ts'

const env = import.meta.env
export const oidcConfigured = Boolean(env.VITE_OIDC_CLIENT_ID || env.VITE_OIDC_ISSUER)
const issuer: string = env.VITE_OIDC_ISSUER || ''
const clientId: string = env.VITE_OIDC_CLIENT_ID || ''
const callback = window.location.origin + '/auth/callback'

export const manager = issuer && clientId ? new UserManager({
  authority: issuer,
  client_id: clientId,
  redirect_uri: callback,
  post_logout_redirect_uri: window.location.origin + '/',
  response_type: 'code',
  scope: env.VITE_OIDC_SCOPE || 'openid profile',
  ...(env.VITE_OIDC_RESOURCE ? {resource: env.VITE_OIDC_RESOURCE} : {}),
  userStore: new WebStorageStateStore({store: window.sessionStorage}),
  automaticSilentRenew: false,
  monitorSession: false,
}) : null

export const studioFetch: typeof fetch = async (input, init) => {
  const request = new Request(input, init)
  if (manager) {
    const user = await manager.getUser()
    if (user && !user.expired) request.headers.set('Authorization', 'Bearer ' + user.access_token)
  }
  return fetch(request)
}
