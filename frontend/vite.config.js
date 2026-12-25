import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The API is proxied through the dev server so the browser only ever talks to one
// origin. This is what makes the app work behind the preview proxy, where the
// browser cannot reach 127.0.0.1:8000 directly.
export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    allowedHosts: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      '/health': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      '/docs': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      '/openapi.json': { target: 'http://127.0.0.1:8000', changeOrigin: true }
    }
  },
  build: { outDir: 'dist', sourcemap: false }
})
