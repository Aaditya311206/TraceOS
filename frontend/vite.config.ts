import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwind()],
  server: {
    host: '127.0.0.1', port: 5173, strictPort: true,
    proxy: {
      '/api': {
        target: process.env.TRACEOS_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
        configure(proxy) {
          proxy.on('proxyReq', (outgoing, incoming) => {
            const origin = incoming.headers.origin
            if (origin === `http://${incoming.headers.host}`) {
              outgoing.setHeader('origin', `http://${outgoing.getHeader('host')}`)
            }
          })
        },
      },
    },
  },
})
