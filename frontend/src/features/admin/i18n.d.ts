import type en from './locales/en.json'

declare global {
  interface SynaFeatureNamespaces {
    admin: typeof en
  }
}
