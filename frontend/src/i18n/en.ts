import type { ResourceLanguage } from 'i18next'

export default import.meta.glob<ResourceLanguage>('../features/*/locales/en.json', {
  eager: true,
  import: 'default',
})
