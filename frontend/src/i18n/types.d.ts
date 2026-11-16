import type devEn from '@/dev/locales/en.json'
import type { resources } from './index'

declare module 'i18next' {
  interface CustomTypeOptions {
    defaultNS: 'common'
    // The dev namespace is registered at runtime by src/dev/i18n.ts, in development only.
    resources: (typeof resources)['en'] & { dev: typeof devEn }
  }
}
