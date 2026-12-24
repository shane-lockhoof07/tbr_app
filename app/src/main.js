import { createApp } from 'vue'
import { createPinia } from 'pinia'
import router from './router'
import { installUnauthorizedHandler } from './stores/auth'
// Imported here, not from style.css: Tailwind inlines CSS imports and would
// lose the paths to the font files.
import '@fontsource-variable/newsreader'
import './style.css'
import 'vue-virtual-scroller/dist/vue-virtual-scroller.css'
import App from './App.vue'

const app = createApp(App)
const pinia = createPinia()

app.use(pinia)
app.use(router)
installUnauthorizedHandler(router)
app.mount('#app')

// Covers used to be cached as opaque (no-cors) responses. They are requested
// with CORS now and cached under a new name; the old entries would only take
// up quota, so drop them.
if (typeof caches !== 'undefined') {
  caches.delete('book-covers').catch(() => {})
}
