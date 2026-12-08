import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

const target = process.env.GATEWAY_URL || 'http://127.0.0.1:8000'
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target, changeOrigin: true, rewrite: (path) => path.replace(/^\/api(?=\/|$)/, '') },
      '/openapi.json': { target, changeOrigin: true },
    },
  },
  test: { environment: 'jsdom', setupFiles: ['./src/test-setup.ts'], restoreMocks: true },
})
