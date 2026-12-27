import type en from './locales/en.json'

declare global {
  interface SynaFeatureNamespaces {
    blocks: typeof en
  }
}
