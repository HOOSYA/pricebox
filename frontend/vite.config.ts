/// <reference types="vitest/config" />
import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { VitePWA } from 'vite-plugin-pwa'

export default defineConfig({
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  plugins: [
    vue(),
    VitePWA({
      // Регистрация своя (composables/appUpdate.ts): воркер обновляется сразу, а страница перезагружается,
      // только когда не потеряет ввод. Клиент плагина (virtual:pwa-register) не используем — он перезагружал всегда.
      injectRegister: false,
      includeAssets: ['icon.svg'],
      manifest: false, // название и цвет компании — /api/public/manifest
      workbox: {
        importScripts: ['push-sw.js'], // push-уведомления: показ и переход по нажатию
        skipWaiting: true,
        clientsClaim: true,
        cleanupOutdatedCaches: true,
        navigateFallbackDenylist: [/^\/api/, /^\/media/],
        runtimeCaching: [
          // значок для заставки запуска и ярлыка — из кэша, без ожидания сети
          { urlPattern: /\/api\/public\/icon\//, handler: 'StaleWhileRevalidate', options: { cacheName: 'icons' } },
          { urlPattern: /\/media\//, handler: 'CacheFirst',
            options: { cacheName: 'media', expiration: { maxEntries: 600, maxAgeSeconds: 60 * 60 * 24 * 30 } } },
          { urlPattern: /\/api\/(public|catalog)\//, handler: 'NetworkFirst',
            options: { cacheName: 'catalog', networkTimeoutSeconds: 4 } },
        ],
      },
    }),
  ],
  // Старые Android System WebView и браузеры: без понижения синтаксиса (?. ?? и т. п.) бандл падает
  // с SyntaxError — белый экран. Chrome 64 — самый старый с модулями и import.meta, ниже не запустится вовсе
  // (boot.js покажет «обновите браузер»). Недостающие функции (Object.fromEntries и др.) — в boot.js.
  build: { target: ['chrome64', 'safari13', 'firefox78', 'edge79'] },
  server: { proxy: { '/api': 'http://localhost:8000', '/media': 'http://localhost:8000' } },
  test: {
    environment: 'jsdom',
    include: ['src/**/__tests__/*.test.ts'],
    unstubEnvs: true,
    unstubGlobals: true,
  },
})
