import { createRouter, createWebHistory } from 'vue-router'
import HomePage from '@/pages/HomePage.vue'
import { tokens } from '@/api/client'
import { lazy } from './lazy'

export const router = createRouter({
  history: createWebHistory(),
  scrollBehavior: (_to, _from, saved) => saved ?? { top: 0 },
  routes: [
    { path: '/', component: HomePage },
    { path: '/catalog', component: lazy(() => import('@/pages/CatalogPage.vue')) },
    { path: '/preorder', component: lazy(() => import('@/pages/PreorderPage.vue')) },
    { path: '/cart', component: lazy(() => import('@/pages/CartPage.vue')) },
    { path: '/checkout', component: lazy(() => import('@/pages/CheckoutPage.vue')) },
    { path: '/orders/:id', component: lazy(() => import('@/pages/OrderPage.vue')), props: true },
    { path: '/chat', component: lazy(() => import('@/pages/ChatPage.vue')) },
    { path: '/call', component: lazy(() => import('@/pages/CallPage.vue')) },
    { path: '/net', component: lazy(() => import('@/pages/NetCheckPage.vue')) },
    { path: '/credits', component: lazy(() => import('@/pages/CreditsPage.vue')) },
    { path: '/profile', component: lazy(() => import('@/pages/ProfilePage.vue')) },
    { path: '/invite/:token', component: lazy(() => import('@/pages/InvitePage.vue')) },
    { path: '/org-invite', component: lazy(() => import('@/pages/OrgInvitePage.vue')) },
    { path: '/login', component: lazy(() => import('@/pages/LoginPage.vue')) },
    { path: '/setup', component: lazy(() => import('@/pages/SetupPage.vue')), meta: { bare: true } },
    { path: '/auth/email/verify', component: lazy(() => import('@/pages/auth/AuthCallback.vue')), props: { kind: 'verify' } },
    { path: '/auth/email/reset', component: lazy(() => import('@/pages/auth/AuthCallback.vue')), props: { kind: 'reset' } },
    { path: '/auth/email/magic', component: lazy(() => import('@/pages/auth/AuthCallback.vue')), props: { kind: 'magic' } },
    { path: '/auth/email/bind', component: lazy(() => import('@/pages/auth/AuthCallback.vue')), props: { kind: 'bind' } },
    { path: '/m/:token', component: lazy(() => import('@/pages/auth/AuthCallback.vue')), props: { kind: 'mail' } },
    { path: '/unsubscribe', component: lazy(() => import('@/pages/UnsubscribePage.vue')) },
    { path: '/auth/done', component: lazy(() => import('@/pages/auth/AuthCallback.vue')), props: { kind: 'done' } },
    // Админка — отдельный ленивый чанк, клиенту не загружается
    { path: '/admin/login', component: lazy(() => import('@/pages/admin/AdminLogin.vue')), meta: { admin: true } },
    {
      path: '/admin', component: lazy(() => import('@/pages/admin/AdminLayout.vue')), meta: { admin: true },
      children: [
        { path: '', component: lazy(() => import('@/pages/admin/AdminHome.vue')), meta: { admin: true } },
        { path: 'prices', component: lazy(() => import('@/pages/admin/AdminPrices.vue')), meta: { admin: true } },
        { path: 'prices/:id', component: lazy(() => import('@/pages/admin/AdminPriceVersion.vue')), props: true, meta: { admin: true } },
        { path: 'orders', component: lazy(() => import('@/pages/admin/AdminOrders.vue')), meta: { admin: true } },
        { path: 'supply', component: lazy(() => import('@/pages/admin/AdminSupply.vue')), meta: { admin: true } },
        { path: 'preorder', component: lazy(() => import('@/pages/admin/AdminPreorder.vue')), meta: { admin: true } },
        { path: 'warehouse', component: lazy(() => import('@/pages/admin/AdminWarehouse.vue')), meta: { admin: true } },
        { path: 'warehouse/:id', component: lazy(() => import('@/pages/admin/AdminPick.vue')), props: true, meta: { admin: true, pick: true } },
        { path: 'orders/:id', component: lazy(() => import('@/pages/admin/AdminOrder.vue')), props: true, meta: { admin: true } },
        { path: 'chats/:cid?', component: lazy(() => import('@/pages/admin/AdminChats.vue')), meta: { admin: true, full: true } },
        { path: 'customers', component: lazy(() => import('@/pages/admin/AdminCustomers.vue')), meta: { admin: true } },
        { path: 'customers/:id', component: lazy(() => import('@/pages/admin/AdminCustomer.vue')), props: true, meta: { admin: true } },
        { path: 'catalog', component: lazy(() => import('@/pages/admin/AdminCatalog.vue')), meta: { admin: true } },
        { path: 'catalog/:id', component: lazy(() => import('@/pages/admin/AdminProduct.vue')), props: true, meta: { admin: true } },
        { path: 'users', component: lazy(() => import('@/pages/admin/AdminUsers.vue')), meta: { admin: true } },
        { path: 'mailing', component: lazy(() => import('@/pages/admin/AdminMailing.vue')), meta: { admin: true } },
        { path: 'settings', component: lazy(() => import('@/pages/admin/AdminSettings.vue')), meta: { admin: true } },
        // только роль «Разработчик» (проверка — на странице и на сервере)
        { path: 'dev/crocus', component: lazy(() => import('@/pages/admin/AdminDevCrocus.vue')), meta: { admin: true, dev: true } },
        // неизвестный адрес внутри управления — «нет страницы» в оформлении управления, а не магазина
        { path: ':pathMatch(.*)*', component: lazy(() => import('@/pages/NotFound.vue')), meta: { admin: true } },
      ],
    },
    { path: '/:pathMatch(.*)*', component: lazy(() => import('@/pages/NotFound.vue')) },
  ],
})

// Разделы управления без сессии сотрудника: входим по аккаунту сайта, иначе — страница входа с возвратом.
// Проверка на каждом переходе (а не только при входе в /admin): сессия могла истечь, пока работали в управлении.
router.beforeEach(async (to) => {
  if (!/^\/admin(\/|$)/.test(to.path) || to.path === '/admin/login' || tokens.staff) return true
  const { switchToAdmin } = await import('@/api/admin')
  return (await switchToAdmin()) ? true : { path: '/admin/login', query: { next: to.fullPath } }
})
