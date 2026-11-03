import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// https://vite.dev/config/
export default defineConfig({
  plugins: [vue()],
  test: {
    include: ['src/**/*.test.{js,ts}'],
  },
  server: {
    host: true,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
      '/chat_uploads': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
