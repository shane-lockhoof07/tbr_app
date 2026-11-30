import { createApp } from 'vue'
import { createPinia } from 'pinia'
import router from './router'
import { installUnauthorizedHandler } from './stores/auth'
import './style.css'
import 'vue-virtual-scroller/dist/vue-virtual-scroller.css'
import App from './App.vue'

const app = createApp(App)
const pinia = createPinia()

app.use(pinia)
app.use(router)
installUnauthorizedHandler(router)
app.mount('#app')
