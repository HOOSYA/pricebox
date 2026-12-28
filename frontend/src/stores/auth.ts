import { defineStore } from 'pinia'
import { api, ApiError, tokens } from '@/api/client'
import type { AuthResult, Customer, LoginProvider, Providers } from '@/api/types'
import { tg } from '@/composables/telegram'
import { useCart, usePreCart } from '@/stores/cart'

/** Новый способ входа, ожидающий выбора «создать аккаунт / у меня уже есть» (живёт 20 минут на сервере) */
/** Ссылку из письма открыли на другом устройстве — оттуда можно разрешить вход и сюда, нажав код сверки */
export interface OtherDevice { k: string; device: string; when: string; choices: number[] }
/** Ожидание письма со ссылкой на этом устройстве (rid) и код сверки, который здесь показан */
export interface MagicWait { rid: string; pin: number; exp: number }
/** Подтверждение почты открыли не там, где регистрировались */
export interface VerifyAsk { status: 'confirm'; email: string; device: string; when: string }

export interface PendingTicket { ticket: string; provider: LoginProvider; provider_label: string; name: string; hint: string | null }

const TICKET_KEY = 'auth_ticket'
const BOT_POLL_MS = 1500
/** Ожидание подтверждения в боте — на устройстве: телефон может выгрузить приложение, пока человек в Telegram/MAX */
const BOT_KEY = 'auth_bot_wait'
interface PendingBot { code: string; exp: number }
let resumeCtrl: AbortController | null = null

function pendingBot(): PendingBot | null {
  try {
    const p = JSON.parse(localStorage.getItem(BOT_KEY) || 'null') as PendingBot | null
    return p && p.exp > Date.now() ? p : null
  } catch { return null }
}
/** Пауза между опросами; при возврате в приложение — сразу, не дожидаясь таймера */
function nap(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve) => {
    const done = () => { clearTimeout(t); document.removeEventListener('visibilitychange', onVis); signal.removeEventListener('abort', done); resolve() }
    const onVis = () => { if (document.visibilityState === 'visible') done() }
    const t = setTimeout(done, ms)
    document.addEventListener('visibilitychange', onVis)
    signal.addEventListener('abort', done)
  })
}

export const useAuth = defineStore('auth', {
  state: () => ({
    customer: null as Customer | null,
    providers: null as Providers | null,
    ready: false,
    ticket: JSON.parse(sessionStorage.getItem(TICKET_KEY) || 'null') as PendingTicket | null,
  }),
  getters: { isAuthed: (s) => !!s.customer },
  actions: {
    async init() {
      if (tokens.customer) {
        try { this.setCustomer(await api<Customer>('/me')) } catch (e) {
          if (e instanceof ApiError && e.status === 401) tokens.customer = null
        }
      }
      // В Mini App входим автоматически по initData (проверяется на сервере)
      const w = tg()
      if (w && !this.customer) {
        try { await this.handle(await api<AuthResult>('/auth/telegram/webapp', { method: 'POST', body: { init_data: w.initData } })) }
        catch { /* бот не настроен — остаёмся гостем */ }
      }
      // Мини-приложение MAX (window.WebApp из MAX Bridge)
      const mx = (window as any).WebApp
      if (!w && mx?.initData && !this.customer) {
        try { await this.handle(await api<AuthResult>('/auth/max/webapp', { method: 'POST', body: { init_data: mx.initData } })) }
        catch { /* MAX не включён */ }
      }
      this.ready = true
      this.resumeBot()
      // Корзина и профиль с другого устройства — при возврате на вкладку
      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible' && this.customer) { useCart().pull(); usePreCart().pull(); this.refresh() }
      })
    },
    setCustomer(c: Customer) {
      const first = !this.customer || this.customer.id !== c.id
      this.customer = c
      if (first) { useCart().attach(c.id); usePreCart().attach(c.id) }
    },
    /** Перечитать профиль (статус одобрения мог поменяться) */
    async refresh() {
      if (!tokens.customer) return
      try { this.customer = await api<Customer>('/me') } catch { /* сеть — попробуем позже */ }
    },
    async loadProviders(force = false) {
      if (!this.providers || force) this.providers = await api<Providers>('/auth/providers')
      return this.providers
    },
    setTicket(t: PendingTicket | null) {
      this.ticket = t
      t ? sessionStorage.setItem(TICKET_KEY, JSON.stringify(t)) : sessionStorage.removeItem(TICKET_KEY)
    },
    /**
     * Результат любого входа. 'new' — способ входа ещё не знаком: запоминаем билет, страница входа предложит выбор.
     * Если билет уже был и человек вошёл старым способом — новый способ привязывается к его аккаунту.
     */
    async handle(r: AuthResult): Promise<AuthResult['status']> {
      if (r.status === 'new') {
        this.setTicket({ ticket: r.ticket, provider: r.provider, provider_label: r.provider_label, name: r.name, hint: r.hint })
        return 'new'
      }
      if (r.status === 'ok') tokens.customer = r.token
      this.setCustomer(r.customer)
      if (r.status === 'ok' && this.ticket) await this.attachTicket()
      return r.status
    },
    /** «Создать аккаунт» на экране первого входа */
    async createFromTicket() {
      if (!this.ticket) return
      const r = await api<AuthResult>('/auth/ticket/create', { method: 'POST', body: { ticket: this.ticket.ticket } })
      this.setTicket(null)
      await this.handle(r)
    },
    async attachTicket() {
      const t = this.ticket
      if (!t) return
      this.setTicket(null)
      try {
        const r = await api<AuthResult>('/auth/ticket/attach', { method: 'POST', body: { ticket: t.ticket } })
        if (r.status !== 'new') this.setCustomer(r.customer)
      } catch { /* билет истёк — способ входа можно привязать в профиле */ }
    },
    async loginTelegramWidget(data: Record<string, unknown>, link = false) {
      return this.handle(await api<AuthResult>('/auth/telegram/widget', { method: 'POST', body: { ...data, link } }))
    },
    /** Вход/привязка через бота (Telegram, MAX): ссылка на бота + ожидание подтверждения кнопкой в боте */
    async botStart(provider: 'telegram' | 'max', link = false) {
      resumeCtrl?.abort()
      // Внутри Mini App Telegram подпись initData доказывает, что подтверждать будет тот же человек на этом же телефоне
      const init_data = provider === 'telegram' ? tg()?.initData || undefined : undefined
      const r = await api<{ code: string; url: string; expires_in: number; pin: number }>('/auth/bot/start', { method: 'POST', body: { provider, link, init_data } })
      localStorage.setItem(BOT_KEY, JSON.stringify({ code: r.code, exp: Date.now() + r.expires_in * 1000 }))
      return r
    },
    botForget() { resumeCtrl?.abort(); localStorage.removeItem(BOT_KEY) },
    /** Кнопка «Войти на этом устройстве» из бота (аккаунт сотрудника, объединение аккаунтов) */
    async botHandoff(token: string) {
      return this.handle(await api<AuthResult>('/auth/bot/handoff', { method: 'POST', body: { token } }))
    },
    /** Приложение перезапустилось, пока человек подтверждал вход в боте, — дожидаемся подтверждения сами */
    async resumeBot() {
      const p = pendingBot()
      if (!p) { localStorage.removeItem(BOT_KEY); return }
      resumeCtrl?.abort()
      const ctrl = (resumeCtrl = new AbortController())
      try {
        const res = await this.botWait(p.code, ctrl.signal, 0)
        if (res === 'new' && location.pathname !== '/login') {
          const { router } = await import('@/router')
          router.push('/login')
        }
      } catch { localStorage.removeItem(BOT_KEY) }
    },
    /** Опрос до подтверждения; signal — отмена (ушли со страницы, нажали «Отмена») */
    /** cancelled — отменили (reason: notme — «Это не я», pin — нажали не тот код); elsewhere — вход выполнится
     *  по кнопке в боте на устройстве владельца Telegram (аккаунт сотрудника или объединение аккаунтов) */
    async botWait(code: string, signal: AbortSignal, firstDelay = BOT_POLL_MS): Promise<AuthResult['status'] | 'expired' | 'cancelled' | 'elsewhere' | 'denied' | 'badpin'> {
      let delay = firstDelay
      while (!signal.aborted) {
        if (delay) await nap(delay, signal)
        delay = BOT_POLL_MS
        if (signal.aborted) break
        let r: AuthResult | { status: 'wait' | 'expired' | 'cancelled' | 'elsewhere'; reason?: string }
        try { r = await api('/auth/bot/poll', { query: { code }, signal }) } catch (e) {
          if (signal.aborted) break
          if (e instanceof ApiError && e.status > 0 && e.status < 500 && e.status !== 429) throw e
          continue // сеть моргнула — продолжаем ждать
        }
        if (r.status === 'wait') continue
        localStorage.removeItem(BOT_KEY)
        if (r.status === 'cancelled' && 'reason' in r && r.reason === 'notme') return 'denied'
        if (r.status === 'cancelled' && 'reason' in r && r.reason === 'pin') return 'badpin'
        if (r.status === 'expired' || r.status === 'cancelled' || r.status === 'elsewhere') return r.status
        return this.handle(r as AuthResult)
      }
      return 'cancelled'
    },
    async startVk(link = false, next = '/profile') {
      const { url } = await api<{ url: string }>('/auth/vk/start', { query: { link, next } })
      location.href = url
    },
    /** Возврат с VK ID: сервер уже обменял код, здесь — одноразовый код результата */
    async done(c: string) {
      return this.handle(await api<AuthResult>('/auth/done', { method: 'POST', body: { c } }))
    },
    async loginEmail(email: string, password: string) {
      return this.handle(await api<AuthResult>('/auth/email/login', { method: 'POST', body: { email, password } }))
    },
    /** Регистрация: true — сразу вошли; false — нужно подтвердить почту (письмо отправлено) */
    async register(email: string, password: string, name: string) {
      const r = await api<{ ok: boolean; status?: 'ok'; token?: string; customer?: Customer; verify?: boolean }>('/auth/email/register', { method: 'POST', body: { email, password, name } })
      if (r.token && r.customer) { await this.handle({ status: 'ok', token: r.token, customer: r.customer }); return true }
      return false
    },
    async magic(email: string): Promise<MagicWait | null> {
      const r = await api<{ ok: boolean; rid?: string; pin?: number; expires_in?: number }>('/auth/email/magic', { method: 'POST', body: { email } })
      return r.rid && r.pin ? { rid: r.rid, pin: r.pin, exp: Date.now() + (r.expires_in || 1800) * 1000 } : null
    },
    /** Ждём, пока ссылку откроют: here — в этом же браузере (сессия уже в хранилище), ok — разрешили вход сюда
     *  с другого устройства, elsewhere — открыли на другом устройстве и там пока не решили */
    async magicPoll(rid: string): Promise<'wait' | 'elsewhere' | 'expired' | 'cancelled' | 'ok' | 'here'> {
      const r = await api<AuthResult | { status: 'wait' | 'elsewhere' | 'expired' | 'cancelled' | 'here' }>('/auth/email/magic/poll', { query: { rid } })
      if (r.status === 'here') {
        if (!tokens.customer) return 'expired'
        this.setCustomer(await api<Customer>('/me'))
        return 'here'
      }
      if (r.status === 'ok') { await this.handle(r as AuthResult); return 'ok' }
      return r.status as 'wait' | 'elsewhere' | 'expired' | 'cancelled'
    },
    /** На открывшем устройстве: разрешить вход на запросившем (верный код) или отказаться */
    async magicApprove(k: string, pin: number | null) {
      return api<{ ok: boolean; status: string }>('/auth/email/magic/approve', { method: 'POST', body: pin === null ? { k, no: true } : { k, pin } })
    },
    async consumeMagic(token: string): Promise<{ status: AuthResult['status']; other: OtherDevice | null }> {
      const r = await api<AuthResult & { other?: OtherDevice }>('/auth/email/magic/consume', { method: 'POST', body: { token } })
      return { status: await this.handle(r), other: r.other || null }
    },
    /** «Это не я — завершить все сеансы» из письма о входе */
    async revokeAll(token: string) {
      const r = await api<{ ok: boolean; sessions: number }>('/auth/revoke-all', { method: 'POST', body: { token } })
      if (tokens.customer) { try { await api('/me') } catch { tokens.customer = null; tokens.staff = null; this.customer = null } }
      return r.sessions
    },
    /** «Открыть прайс» из рассылки: личная ссылка, вход без пароля */
    async enterMail(token: string) {
      return this.handle(await api<AuthResult>('/mail/enter', { method: 'POST', body: { token } }))
    },
    async bindEmail(token: string) {
      return this.handle(await api<AuthResult>('/auth/email/bind', { method: 'POST', body: { token } }))
    },
    async resendVerify(email: string) {
      await api('/auth/email/resend', { method: 'POST', body: { email } })
    },
    /** Подтверждение почты. Открыли не там, где регистрировались — сначала вопрос «это вы?» (VerifyAsk) */
    async verifyEmail(token: string, answer?: 'confirm' | 'deny'): Promise<AuthResult['status'] | VerifyAsk | 'denied'> {
      const r = await api<AuthResult | VerifyAsk | { status: 'denied' }>('/auth/email/verify', {
        method: 'POST', body: { token, confirm: answer === 'confirm', deny: answer === 'deny' } })
      if (r.status === 'confirm') return r as VerifyAsk
      if (r.status === 'denied') return 'denied'
      return this.handle(r as AuthResult)
    },
    async forgot(email: string) {
      await api('/auth/email/forgot', { method: 'POST', body: { email } })
    },
    async reset(token: string, password: string) {
      return this.handle(await api<AuthResult>('/auth/email/reset', { method: 'POST', body: { token, password } }))
    },
    async updateProfile(patch: Partial<Pick<Customer, 'name' | 'phone' | 'company'>>) {
      this.customer = await api<Customer>('/me', { method: 'PATCH', body: patch })
    },
    async logout() {
      // Аккаунт один: выход с сайта закрывает и сессию управления
      if (tokens.staff) await api('/auth/logout', { method: 'POST', staff: true }).catch(() => {})
      try { await api('/auth/logout', { method: 'POST' }) } finally {
        tokens.customer = null
        tokens.staff = null
        this.customer = null
        this.setTicket(null)
        useCart().detach()
        usePreCart().detach()
      }
    },
  },
})
