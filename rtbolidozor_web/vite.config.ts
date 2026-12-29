import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The dev server takes its data from the live site unless told otherwise:
//   BACKEND_URL=http://localhost:8888 npm run dev
const target = process.env.BACKEND_URL ?? 'https://rtbolidozor.astro.cz'
const proxy = { target, changeOrigin: true }

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': proxy,
      '/f.png': proxy,
      '/js9': proxy,
      '/storage': proxy,
      '/portal': proxy,
      '/ws': { ...proxy, ws: true },
    },
  },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: ['src/test/setup.ts'],
    restoreMocks: true,
    unstubGlobals: true,
  },
})
