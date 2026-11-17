import type devEn from '@/dev/locales/en.json'
import type { resources } from './index'

declare global {
  /**
   * Namespaces of the features, one per folder. Each feature adds its own entry
   * in src/features/<feature>/i18n.d.ts:
   *
   *   import type en from './locales/en.json'
   *   declare global {
   *     interface SynaFeatureNamespaces {
   *       feature: typeof en
   *     }
   *   }
   */
  // eslint-disable-next-line @typescript-eslint/no-empty-object-type
  interface SynaFeatureNamespaces {}
}

declare module 'i18next' {
  interface CustomTypeOptions {
    defaultNS: 'common'
    // The dev namespace is registered at runtime by src/dev/i18n.ts, in development only.
    resources: (typeof resources)['en'] & { dev: typeof devEn } & SynaFeatureNamespaces
  }
}
