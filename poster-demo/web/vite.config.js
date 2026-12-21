import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

// Local demo. Only browser-facing routes are forwarded, never /internal.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'POSTER_')
  const java = env.POSTER_MALL_URL || 'http://127.0.0.1:8800'
  const python = env.POSTER_AGENT_URL || 'http://127.0.0.1:8821'
  const server = {
    host: '127.0.0.1', port: 5186, strictPort: true, cors: false,
    proxy: {
      '^/(portal/poster/tasks|admin/poster)(/|[?]|$)': {
        target: java,
        configure(proxy) {
          proxy.on('proxyReq', (req, incoming) => {
            const session = (incoming.headers.cookie || '').split(/; */).find(c => c.startsWith('mall='))
            req.removeHeader('cookie')
            req.removeHeader('mall')
            if (session) req.setHeader('cookie', session)
          })
        }
      },
      '^/(catalog|mode|shops|tasks|projects|ips|schemas|douyin|dev/eval|static)(/|[?]|$)': {
        target: python,
        configure(proxy) {
          proxy.on('proxyReq', (req, incoming) => {
            const cookies = (incoming.headers.cookie || '').split(/; */).filter(c => !c.startsWith('mall='))
            req.setHeader('cookie', cookies.join('; '))
          })
        }
      }
    }
  }
  return { plugins: [vue()], server, preview: server }
})
