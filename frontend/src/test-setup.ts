import '@testing-library/jest-dom/vitest'
import { configure } from '@testing-library/react'
import i18n, { i18nReady } from '@/i18n'

// A loaded machine can take more than the default second to show an answer.
configure({ asyncUtilTimeout: 4000 })

await i18nReady
await i18n.loadLanguages(['en', 'it'])

// jsdom lacks a few browser APIs that Radix and cmdk rely on.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false
Element.prototype.releasePointerCapture ??= () => {}
window.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addEventListener: () => {},
  removeEventListener: () => {},
  addListener: () => {},
  removeListener: () => {},
  dispatchEvent: () => false,
})) as unknown as typeof window.matchMedia
