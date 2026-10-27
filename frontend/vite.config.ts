import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'
import path from 'node:path'

const browserHeaders = {
  "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwind()],
  resolve: {
    alias: { "@": path.resolve(import.meta.dirname, "./src") },
  },
  server: { headers: browserHeaders },
  preview: { headers: browserHeaders },
})
