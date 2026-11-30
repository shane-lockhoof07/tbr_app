import { createRouter, createWebHistory } from 'vue-router'
import Home from '../views/Home.vue'
import { useAuthStore } from '../stores/auth'

const routes = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('../views/Login.vue'),
    meta: { public: true },
  },
  {
    path: '/account',
    name: 'Account',
    component: () => import('../views/Account.vue'),
  },
  {
    path: '/admin',
    name: 'Admin',
    component: () => import('../views/Admin.vue'),
    meta: { admin: true },
  },
  {
    path: '/',
    name: 'Home',
    component: Home
  },
  {
    path: '/add',
    name: 'AddBook',
    component: () => import('../views/AddBook.vue'),
    meta: { owns: true },
  },
  {
    path: '/search',
    name: 'Search',
    component: () => import('../views/Search.vue'),
    meta: { owns: true },
  },
]

const router = createRouter({
  // Web history, not hash: there is a real server now. Vite and the production
  // nginx both fall back to index.html, and BASE_URL carries the /tbr/ prefix
  // the app is built with.
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

// The UI hides what a user cannot do, but the API enforces it; these guards
// only keep people off screens that would just show errors.
router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (!auth.checked) await auth.load()

  if (to.meta.public) {
    return auth.user && to.name === 'Login' ? { path: '/' } : true
  }
  if (!auth.user) {
    return { name: 'Login', query: to.fullPath !== '/' ? { next: to.fullPath } : {} }
  }
  if (to.meta.admin && !auth.isAdmin) return { path: '/' }
  if (to.meta.owns && !auth.canOwnBooks) return { path: '/' }
  return true
})

export default router
