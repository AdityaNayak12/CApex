import { defineConfig, loadEnv, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'
import path from 'node:path'
import { contentSecurityPolicy } from './src/lib/csp.ts'

const browserHeaders = {
  "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
}

// Production builds only: the dev server needs inline scripts and websockets for hot reload.
const cspMeta = (apiBaseUrl: string): Plugin => ({
  name: 'capex-csp',
  apply: 'build',
  transformIndexHtml: () => [
    { tag: 'meta', attrs: { 'http-equiv': 'Content-Security-Policy', content: contentSecurityPolicy(apiBaseUrl) }, injectTo: 'head-prepend' },
  ],
})

// https://vite.dev/config/
export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwind(), cspMeta(loadEnv(mode, process.cwd(), 'VITE_').VITE_API_BASE_URL || 'http://localhost:8000')],
  resolve: {
    alias: { "@": path.resolve(import.meta.dirname, "./src") },
  },
  server: { headers: browserHeaders },
  preview: { headers: browserHeaders },
}))
