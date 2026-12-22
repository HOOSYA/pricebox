/// <reference types="vite/client" />
/// <reference types="vite-plugin-pwa/client" />
declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const c: DefineComponent<object, object, unknown>
  export default c
}

// Заставка и запасной экран из public/boot.js
interface Window {
  __bootReady?: () => void
  __bootFail?: (text?: string) => void
}
