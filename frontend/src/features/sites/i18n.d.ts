import type en from './locales/en.json'

declare global {
  interface SynaFeatureNamespaces {
    sites: typeof en
  }
}
