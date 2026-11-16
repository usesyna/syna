import i18n from 'i18next'
import LanguageDetector from 'i18next-browser-languagedetector'
import { initReactI18next } from 'react-i18next'
import enCommon from './locales/en/common.json'
import itCommon from './locales/it/common.json'

export const SUPPORTED_LANGUAGES = ['en', 'it'] as const
export type Language = (typeof SUPPORTED_LANGUAGES)[number]

export const resources = {
  en: { common: enCommon },
  it: { common: itCommon },
} as const

void i18n
  .use(LanguageDetector)
  .use(initReactI18next)
  .init({
    resources,
    supportedLngs: SUPPORTED_LANGUAGES,
    nonExplicitSupportedLngs: true,
    fallbackLng: 'en',
    defaultNS: 'common',
    ns: ['common'],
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

export default i18n
