// What search engines and assistants read about a page, as schema.org data (JSON-LD).
// It only repeats what the page says: no ratings, no figures that are not on the site.
import { contactEmail, githubUrl, licenceUrl, repoPublic, site } from '../config';
import type { Locale } from '../i18n/ui';

export type Thing = Record<string, unknown>;

const url = (path: string) => new URL(path, site).href;
const ORG = `${site}/#organization`;
const plain = (html: string) => html.replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').trim();

export const organization: Thing = {
  '@type': 'Organization',
  '@id': ORG,
  name: 'Syna',
  url: `${site}/`,
  logo: url('/apple-touch-icon.png'),
  email: contactEmail,
  ...(repoPublic ? { sameAs: [githubUrl] } : {}),
};

export const website = (locale: Locale): Thing => ({
  '@type': 'WebSite',
  '@id': `${site}/#website`,
  name: 'Syna',
  url: `${site}/`,
  inLanguage: locale,
  publisher: { '@id': ORG },
});

export const software = (locale: Locale, description: string): Thing => ({
  '@type': 'SoftwareApplication',
  '@id': `${site}/#software`,
  name: 'Syna',
  description,
  url: url(locale === 'it' ? '/it/' : '/'),
  image: url(`/og/og-${locale}.png`),
  applicationCategory: 'BusinessApplication',
  operatingSystem: 'Linux, macOS (Docker)',
  license: licenceUrl,
  isAccessibleForFree: true,
  offers: { '@type': 'Offer', price: '0', priceCurrency: 'EUR' },
  softwareHelp: url('/docs/'),
  publisher: { '@id': ORG },
  ...(repoPublic ? { downloadUrl: `${githubUrl}/releases/latest` } : {}),
});

export const questions = (items: readonly (readonly [string, string])[]): Thing => ({
  '@type': 'FAQPage',
  mainEntity: items.map(([question, answer]) => ({
    '@type': 'Question',
    name: plain(question),
    acceptedAnswer: { '@type': 'Answer', text: plain(answer) },
  })),
});

export const breadcrumbs = (trail: { name: string; path: string }[]): Thing => ({
  '@type': 'BreadcrumbList',
  itemListElement: trail.map(({ name, path }, i) => ({ '@type': 'ListItem', position: i + 1, name, item: url(path) })),
});

export const article = (title: string, description: string, path: string, section: string): Thing => ({
  '@type': 'TechArticle',
  headline: title,
  description,
  url: url(path),
  articleSection: section,
  inLanguage: 'en',
  image: url('/og/og-en.png'),
  about: { '@id': `${site}/#software` },
  author: { '@id': ORG },
  publisher: { '@id': ORG },
});

/** One script for the page. "<" is escaped so no text can close it. */
export const graph = (things: Thing[]) =>
  JSON.stringify({ '@context': 'https://schema.org', '@graph': [organization, ...things] }).replace(/</g, '\\u003c');
