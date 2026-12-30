import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'
import { VitePWA } from 'vite-plugin-pwa'

// https://vite.dev/config/
export default defineConfig(({ command }) => ({
  plugins: [
    vue(),
    VitePWA({
      registerType: 'autoUpdate',
      // The app is served from /tbr/ in production but / in dev, so the scope
      // and start_url follow the build's base rather than being hardcoded.
      includeAssets: ['favicon.svg', 'apple-touch-icon.png'],
      manifest: {
        name: 'My Books',
        short_name: 'Books',
        description: 'Your to-be-read list and library',
        // Relative, so they resolve against whatever base the app is built
        // with — '/tbr/' on the Pi, '/' locally.
        start_url: '.',
        scope: '.',
        display: 'standalone',
        orientation: 'portrait',
        // Matches the bookcase, so the status bar and splash blend in rather
        // than framing the app in white.
        background_color: '#4a2c12',
        theme_color: '#4a2c12',
        icons: [
          { src: 'pwa-192.png', sizes: '192x192', type: 'image/png' },
          { src: 'pwa-512.png', sizes: '512x512', type: 'image/png' },
          {
            src: 'pwa-512.png',
            sizes: '512x512',
            type: 'image/png',
            purpose: 'maskable',
          },
        ],
      },
      workbox: {
        globPatterns: ['**/*.{js,css,html,svg,png,jpg,ico,woff2}'],
        // The API must never be served from cache: a stale shelf is worse than
        // an error, because it looks correct.
        navigateFallbackDenylist: [/^\/tbr\/(api|r)\//, /^\/api\//],
        runtimeCaching: [
          {
            // Book covers come from Open Library and change essentially never,
            // so they are worth keeping — this is what makes the shelves load
            // instantly on a second visit.
            //
            // The <img> tags request covers with crossorigin="anonymous", so
            // responses are real 200s rather than opaque. Opaque responses are
            // padded to several MB each in the storage quota, which is why the
            // old cache had to stay small enough that a large library kept
            // evicting and refetching its own covers. 'book-covers-v2' leaves
            // those opaque entries behind: served to a CORS request they would
            // fail to load (main.js deletes the old cache).
            urlPattern: /^https:\/\/covers\.openlibrary\.org\/.*/i,
            handler: 'CacheFirst',
            options: {
              cacheName: 'book-covers-v2',
              expiration: {
                maxEntries: 4000,
                maxAgeSeconds: 60 * 60 * 24 * 180,
                purgeOnQuotaError: true,
              },
              cacheableResponse: { statuses: [200] },
            },
          },
          {
            // The library itself: served from network, with the last response
            // kept so an offline launch shows the shelves read-only rather
            // than an error page.
            urlPattern: ({ url }) => url.pathname.includes('/api/books'),
            handler: 'NetworkFirst',
            options: {
              cacheName: 'library',
              networkTimeoutSeconds: 5,
              expiration: { maxEntries: 32, maxAgeSeconds: 60 * 60 * 24 },
              cacheableResponse: { statuses: [0, 200] },
            },
          },
        ],
      },
      // A service worker in dev would cache the dev server's modules and make
      // hot reload behave strangely.
      devOptions: { enabled: false },
    }),
  ],
  server: {
    // Proxy /api to the backend container so the dev server is same-origin,
    // matching how nginx serves the app in production. Without this the browser
    // would need CORS and a different API base in each environment.
    proxy: {
      '/api': {
        target: 'http://localhost:8091',
        changeOrigin: true,
      },
    },
  },
}))
