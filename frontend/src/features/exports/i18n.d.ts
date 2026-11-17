import type en from './locales/en.json'

declare global {
  interface SynaFeatureNamespaces {
    exports: typeof en
  }
}
