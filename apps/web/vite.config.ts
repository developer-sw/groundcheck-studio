import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => {
  const env = { ...loadEnv(mode, '../..', ''), ...process.env }
  return {
    plugins: [react()],
    envDir: '../..',
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': {
          target: env.API_PROXY_TARGET || 'http://127.0.0.1:8000',
          headers:
            mode === 'development' && env.APP_ENV === 'development' &&
            !env.VITE_OIDC_ISSUER && env.STUDIO_LOCAL_AUTH === 'true'
              ? { Authorization: 'Bearer local-editor' }
              : {},
        },
      },
    },
  }
})
