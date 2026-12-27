import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        configure: (proxy) => {
          // If the backend dies while it streams, end the browser's connection too.
          // Otherwise the dashboard would wait for the next event that never comes.
          proxy.on('proxyRes', (fromBackend, _request, toBrowser) => {
            fromBackend.on('close', () => {
              if (!fromBackend.complete) toBrowser.destroy()
            })
          })
        },
      },
    },
  },
})
