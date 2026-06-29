import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5174,
    proxy: {
      '/runs':        'http://localhost:8080',
      '/suites':      'http://localhost:8080',
      '/scores':      'http://localhost:8080',
      '/regressions': 'http://localhost:8080',
      '/stats':       'http://localhost:8080',
      '/health':      'http://localhost:8080',
    }
  }
})