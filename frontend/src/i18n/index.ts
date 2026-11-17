import i18n from 'i18next'
import type { ResourceLanguage } from 'i18next'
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

/*
 * Every feature owns a namespace named after its folder:
 * src/features/<feature>/locales/<language>.json. They are picked up here, so
 * adding a feature never touches this file. Its types are declared next to
 * the strings, in src/features/<feature>/i18n.d.ts.
 */
const featureFiles = import.meta.glob<ResourceLanguage>('../features/*/locales/*.json', {
  eager: true,
  import: 'default',
})

export const featureResources: Record<string, Record<string, ResourceLanguage>> = {}
for (const [path, strings] of Object.entries(featureFiles)) {
  const match = /features\/([^/]+)\/locales\/([^/]+)\.json$/.exec(path)
  if (!match) continue
  const [, namespace, language] = match as unknown as [string, string, string]
  featureResources[language] ??= {}
  featureResources[language][namespace] = strings
}

void i18n
  .use(LanguageDetector)
  .use(initReactI18next)
  .init({
    resources: {
      en: { ...featureResources.en, ...resources.en },
      it: { ...featureResources.it, ...resources.it },
    },
    supportedLngs: SUPPORTED_LANGUAGES,
    nonExplicitSupportedLngs: true,
    fallbackLng: 'en',
    defaultNS: 'common',
    ns: ['common', ...Object.keys(featureResources.en ?? {})],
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
