import type en from './locales/en.json'

declare global {
  interface SynaFeatureNamespaces {
    sharing: typeof en
  }
}
