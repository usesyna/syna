import i18n from 'i18next'
import type { BackendModule } from 'i18next'
import LanguageDetector from 'i18next-browser-languagedetector'
import { initReactI18next } from 'react-i18next'
import english from './en'
import enCommon from './locales/en/common.json'
import itCommon from './locales/it/common.json'

export const SUPPORTED_LANGUAGES = ['en', 'it'] as const
export type Language = (typeof SUPPORTED_LANGUAGES)[number]

// English is the fallback for every language, so it ships with the entry.
export const resources = {
  en: {
    ...Object.fromEntries(
      Object.entries(english).map(([path, strings]) => [path.split('/')[2]!, strings]),
    ),
    common: enCommon,
    features: {},
  },
  it: { common: itCommon },
} as const

// Load the other language's feature namespaces together so features can look
// up one another's translations synchronously after a language change.
const backend: BackendModule = {
  type: 'backend',
  init() {},
  read(language, namespace, done) {
    if (language !== 'it' || namespace !== 'features') {
      done(null, {})
      return
    }
    void import('./it').then(
      ({ default: files }) => {
        for (const [path, strings] of Object.entries(files)) {
          const feature = path.split('/')[2]!
          i18n.addResourceBundle(language, feature, strings)
        }
        done(null, {})
      },
      (error: unknown) => done(error as Error, false),
    )
  },
}

export const i18nReady = i18n
  .use(LanguageDetector)
  .use(initReactI18next)
  .use(backend)
  .init({
    resources,
    partialBundledLanguages: true,
    load: 'languageOnly',
    supportedLngs: SUPPORTED_LANGUAGES,
    nonExplicitSupportedLngs: true,
    fallbackLng: 'en',
    defaultNS: 'common',
    ns: ['common', 'features'],
    interpolation: { escapeValue: false },
    detection: {
      // In development, ?lang=it switches the language for screenshots.
      order: import.meta.env.DEV
        ? ['querystring', 'localStorage', 'navigator']
        : ['localStorage', 'navigator'],
      lookupQuerystring: 'lang',
      lookupLocalStorage: 'syna.language',
      caches: ['localStorage'],
    },
  })

// Keep the document language in step, for screen readers and hyphenation.
i18n.on('languageChanged', (language) => {
  document.documentElement.lang = language
})
if (i18n.resolvedLanguage) document.documentElement.lang = i18n.resolvedLanguage

export default i18n
