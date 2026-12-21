import { createRouter, createWebHistory } from 'vue-router'
import HomePage from '@/pages/HomePage.vue'
import { tokens } from '@/api/client'

export const router = createRouter({
  history: createWebHistory(),
  scrollBehavior: (_to, _from, saved) => saved ?? { top: 0 },
  routes: [
    { path: '/', component: HomePage },
    { path: '/catalog', component: () => import('@/pages/CatalogPage.vue') },
    { path: '/preorder', component: () => import('@/pages/PreorderPage.vue') },
    { path: '/cart', component: () => import('@/pages/CartPage.vue') },
    { path: '/checkout', component: () => import('@/pages/CheckoutPage.vue') },
    { path: '/orders/:id', component: () => import('@/pages/OrderPage.vue'), props: true },
    { path: '/chat', component: () => import('@/pages/ChatPage.vue') },
    { path: '/call', component: () => import('@/pages/CallPage.vue') },
    { path: '/net', component: () => import('@/pages/NetCheckPage.vue') },
    { path: '/credits', component: () => import('@/pages/CreditsPage.vue') },
    { path: '/profile', component: () => import('@/pages/ProfilePage.vue') },
    { path: '/invite/:token', component: () => import('@/pages/InvitePage.vue') },
    { path: '/login', component: () => import('@/pages/LoginPage.vue') },
    { path: '/setup', component: () => import('@/pages/SetupPage.vue'), meta: { bare: true } },
    { path: '/auth/email/verify', component: () => import('@/pages/auth/AuthCallback.vue'), props: { kind: 'verify' } },
    { path: '/auth/email/reset', component: () => import('@/pages/auth/AuthCallback.vue'), props: { kind: 'reset' } },
    { path: '/auth/email/magic', component: () => import('@/pages/auth/AuthCallback.vue'), props: { kind: 'magic' } },
    { path: '/auth/email/bind', component: () => import('@/pages/auth/AuthCallback.vue'), props: { kind: 'bind' } },
    { path: '/m/:token', component: () => import('@/pages/auth/AuthCallback.vue'), props: { kind: 'mail' } },
    { path: '/unsubscribe', component: () => import('@/pages/UnsubscribePage.vue') },
    { path: '/auth/done', component: () => import('@/pages/auth/AuthCallback.vue'), props: { kind: 'done' } },
    // Админка — отдельный ленивый чанк, клиенту не загружается
    { path: '/admin/login', component: () => import('@/pages/admin/AdminLogin.vue'), meta: { admin: true } },
    {
      path: '/admin', component: () => import('@/pages/admin/AdminLayout.vue'), meta: { admin: true },
      beforeEnter: async (to) => {
        if (tokens.staff) return true
        const { switchToAdmin } = await import('@/api/admin')
        return (await switchToAdmin()) ? true : { path: '/admin/login', query: { next: to.fullPath } }
      },
      children: [
        { path: '', component: () => import('@/pages/admin/AdminHome.vue'), meta: { admin: true } },
        { path: 'prices', component: () => import('@/pages/admin/AdminPrices.vue'), meta: { admin: true } },
        { path: 'prices/:id', component: () => import('@/pages/admin/AdminPriceVersion.vue'), props: true, meta: { admin: true } },
        { path: 'orders', component: () => import('@/pages/admin/AdminOrders.vue'), meta: { admin: true } },
        { path: 'supply', component: () => import('@/pages/admin/AdminSupply.vue'), meta: { admin: true } },
        { path: 'preorder', component: () => import('@/pages/admin/AdminPreorder.vue'), meta: { admin: true } },
        { path: 'warehouse', component: () => import('@/pages/admin/AdminWarehouse.vue'), meta: { admin: true } },
        { path: 'warehouse/:id', component: () => import('@/pages/admin/AdminPick.vue'), props: true, meta: { admin: true, pick: true } },
        { path: 'orders/:id', component: () => import('@/pages/admin/AdminOrder.vue'), props: true, meta: { admin: true } },
        { path: 'chats/:cid?', component: () => import('@/pages/admin/AdminChats.vue'), meta: { admin: true, full: true } },
        { path: 'customers', component: () => import('@/pages/admin/AdminCustomers.vue'), meta: { admin: true } },
        { path: 'customers/:id', component: () => import('@/pages/admin/AdminCustomer.vue'), props: true, meta: { admin: true } },
        { path: 'catalog', component: () => import('@/pages/admin/AdminCatalog.vue'), meta: { admin: true } },
        { path: 'catalog/:id', component: () => import('@/pages/admin/AdminProduct.vue'), props: true, meta: { admin: true } },
        { path: 'users', component: () => import('@/pages/admin/AdminUsers.vue'), meta: { admin: true } },
        { path: 'mailing', component: () => import('@/pages/admin/AdminMailing.vue'), meta: { admin: true } },
        { path: 'settings', component: () => import('@/pages/admin/AdminSettings.vue'), meta: { admin: true } },
      ],
    },
    { path: '/:pathMatch(.*)*', component: () => import('@/pages/NotFound.vue') },
  ],
})
