import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { VitePWA } from 'vite-plugin-pwa'

export default defineConfig({
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  plugins: [
    vue(),
    VitePWA({
      registerType: 'autoUpdate',
      injectRegister: false, // регистрация в main.ts — с проверкой обновлений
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
  server: { proxy: { '/api': 'http://localhost:8000', '/media': 'http://localhost:8000' } },
})
