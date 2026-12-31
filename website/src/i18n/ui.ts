// Shared words of the site chrome, and the helpers that build localized paths.
export type Locale = 'en' | 'it';
export const locales: Locale[] = ['en', 'it'];

/** '/for/teams/' in a locale: '/for/teams/' or '/it/for/teams/'. Paths keep their trailing slash. */
export function localize(path: string, locale: Locale): string {
  if (locale === 'en' || path.startsWith('/docs/') || path === '/docs') return path;
  return path === '/' ? '/it/' : `/it${path}`;
}

/** The locale-neutral path of a page URL: '/it/compare/' -> '/compare/'. */
export function neutral(pathname: string): string {
  return pathname === '/it' || pathname === '/it/' ? '/' : pathname.replace(/^\/it\//, '/');
}

const en = {
  lang: 'en',
  skip: 'Skip to content',
  navLabel: 'Syna',
  showSections: 'Show sections',
  hideSections: 'Hide sections',
  get: 'Get Syna',
  soon: 'Coming 12 January',
  soonShort: 'Coming 12 Jan',
  landingNav: [
    ['#top', 'Overview'],
    ['#features', 'Features'],
    ['#ai', 'AI'],
    ['#privacy', 'Privacy'],
    ['#self-host', 'Self-host'],
  ],
  siteNav: [
    ['/', 'Overview'],
    ['/for/individuals/', 'Individuals'],
    ['/for/companies/', 'Companies'],
    ['/for/teams/', 'Teams'],
    ['/compare/', 'Compare'],
  ],
  docs: 'Docs',
  footer: {
    explore: 'Explore',
    use: 'Use',
    run: 'Run',
    project: 'Project',
    about: 'About',
    overview: 'Overview',
    features: 'Features',
    ai: 'AI and MCP',
    privacy: 'Confidentiality',
    connectors: 'Connectors',
    individuals: 'For individuals',
    companies: 'For companies',
    teams: 'For teams',
    compare: 'Comparison',
    faq: 'Questions',
    install: 'Install',
    docsLink: 'Docs',
    roadmap: 'Roadmap',
    github: 'GitHub',
    sponsor: 'Support Syna',
    waitlist: 'Waitlist',
    privacyNotice: 'Privacy',
    cookies: 'Cookies',
    contact: 'Contact',
    licence: 'Licence',
    soon: 'coming 12 January',
    line: 'Syna. Open source workspace, AGPL-3.0. Made by Gabriele, in Italy.',
  },
  recording: {
    label: 'Recording of this visit',
    question: 'May we record this visit?',
    body: 'Pages, clicks, scrolling and mouse movements show us where the site is unclear. What you type is hidden. The site works the same either way.',
    more: 'How it works',
    no: 'No, thanks',
    yes: 'Yes, that’s fine',
  },
  langName: { en: 'English', it: 'Italiano' },
  notFound: {
    title: 'Page not found',
    heading: 'This address has no page.',
    body: 'It may have moved when the site was rebuilt.',
    home: 'Go to the home page',
    docs: 'Open the documentation',
  },
};

export type Ui = typeof en;

const it: Ui = {
  lang: 'it',
  skip: 'Vai al contenuto',
  navLabel: 'Syna',
  showSections: 'Mostra sezioni',
  hideSections: 'Nascondi sezioni',
  get: 'Scarica Syna',
  soon: 'In arrivo il 12 gennaio',
  soonShort: 'Dal 12 gennaio',
  landingNav: [
    ['#top', 'Panoramica'],
    ['#features', 'Funzioni'],
    ['#ai', 'AI'],
    ['#privacy', 'Riservatezza'],
    ['#self-host', 'Installazione'],
  ],
  siteNav: [
    ['/', 'Panoramica'],
    ['/for/individuals/', 'Per te'],
    ['/for/companies/', 'Aziende'],
    ['/for/teams/', 'Team'],
    ['/compare/', 'Confronto'],
  ],
  docs: 'Documentazione',
  footer: {
    explore: 'Esplora',
    use: 'Per chi',
    run: 'Installa',
    project: 'Progetto',
    about: 'Info',
    overview: 'Panoramica',
    features: 'Funzioni',
    ai: 'AI e MCP',
    privacy: 'Riservatezza',
    connectors: 'Connettori',
    individuals: 'Per te',
    companies: 'Per le aziende',
    teams: 'Per i team',
    compare: 'Confronto',
    faq: 'Domande',
    install: 'Installazione',
    docsLink: 'Documentazione (in inglese)',
    roadmap: 'Roadmap',
    github: 'GitHub',
    sponsor: 'Sostieni Syna',
    waitlist: "Lista d'attesa",
    privacyNotice: 'Privacy',
    cookies: 'Cookie',
    contact: 'Contatti',
    licence: 'Licenza',
    soon: 'in arrivo il 12 gennaio',
    line: 'Syna. Spazio di lavoro open source, AGPL-3.0. Fatto da Gabriele, in Italia.',
  },
  recording: {
    label: 'Registrazione di questa visita',
    question: 'Possiamo registrare questa visita?',
    body: 'Pagine, clic, scorrimento e movimenti del mouse ci mostrano dove il sito non è chiaro. Quello che scrivi viene nascosto. Il sito funziona allo stesso modo in ogni caso.',
    more: 'Come funziona',
    no: 'No, grazie',
    yes: 'Sì, va bene',
  },
  langName: { en: 'English', it: 'Italiano' },
  notFound: {
    title: 'Pagina non trovata',
    heading: 'A questo indirizzo non c’è nessuna pagina.',
    body: 'Forse è stata spostata quando il sito è stato rifatto.',
    home: 'Vai alla home',
    docs: 'Apri la documentazione',
  },
};

export const ui: Record<Locale, Ui> = { en, it };
