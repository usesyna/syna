import i18n from '@/i18n'
import en from './locales/en.json'
import it from './locales/it.json'

// The dev pages carry their own namespace so their strings stay out of production bundles.
i18n.addResourceBundle('en', 'dev', en)
i18n.addResourceBundle('it', 'dev', it)
