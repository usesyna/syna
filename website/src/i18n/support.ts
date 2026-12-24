// Words of the page about supporting the project.
import type { Locale } from './ui';

const en = {
  meta: {
    title: 'Support Syna',
    description: 'Syna is free, with every feature. These are the ways to help it last: sponsoring, reporting, writing, sending a fix.',
  },
  lines: ['Help Syna last.'],
  lede: 'Syna is free to run, for one person or for a company, with every feature. <strong>Support is a choice, and nothing is unlocked by it.</strong>',
  sponsor: 'GitHub Sponsors',
  promiseLabel: 'What stays true',
  promise: '<strong>No feature behind a payment. No limit on users. No licence key to check.</strong> The version you install is the whole thing.',
  waysLines: ['Ways to help.'],
  ways: [
    '<strong>Sponsor.</strong> Once or every month, the amount you like. It pays for the time that goes into fixes, releases and answers.',
    '<strong>Report.</strong> Say what broke and how to see it again. A clear report is half of the fix.',
    '<strong>Write.</strong> Correct a page of the documentation, or the wording of the interface in English or Italian.',
    '<strong>Send a fix.</strong> The contributor guide takes you from a clone to a running Syna in a few commands.',
    '<strong>Tell someone.</strong> A post, a talk, a colleague who is tired of copying things between two tools.',
    '<strong>Your company runs on it?</strong> Write to <a href="mailto:hello@usesyna.com">hello@usesyna.com</a> and say what you need. There is no support plan today, and hearing from you is how one would start.',
  ],
};

export type SupportCopy = typeof en;

const it: SupportCopy = {
  meta: {
    title: 'Sostieni Syna',
    description: 'Syna è gratis, con tutte le funzioni. Ecco come aiutarlo a durare: una donazione, una segnalazione, una pagina scritta meglio, una correzione.',
  },
  lines: ['Aiuta Syna a durare.'],
  lede: 'Syna si usa gratis, da soli o in azienda, con tutte le funzioni. <strong>Sostenerlo è una scelta, e non sblocca niente.</strong>',
  sponsor: 'GitHub Sponsors',
  promiseLabel: 'Cosa resta vero',
  promise: '<strong>Nessuna funzione a pagamento. Nessun limite di utenti. Nessuna chiave di licenza da controllare.</strong> La versione che installi è quella completa.',
  waysLines: ['Come dare una mano.'],
  ways: [
    '<strong>Sostieni.</strong> Una volta o ogni mese, con la cifra che vuoi. Paga il tempo che va in correzioni, nuove versioni e risposte.',
    '<strong>Segnala.</strong> Racconta cosa si è rotto e come rivederlo. Una segnalazione chiara è metà della correzione.',
    '<strong>Scrivi.</strong> Correggi una pagina della documentazione, o le parole dell’interfaccia in italiano o in inglese.',
    '<strong>Manda una correzione.</strong> La guida per chi contribuisce ti porta dal codice a Syna in funzione con pochi comandi.',
    '<strong>Parlane.</strong> Un post, una presentazione, un collega stanco di copiare le cose da uno strumento all’altro.',
    '<strong>La tua azienda lo usa?</strong> Scrivi a <a href="mailto:hello@usesyna.com">hello@usesyna.com</a> e di’ cosa ti serve. Oggi non esiste un piano di assistenza, e potrebbe nascere proprio da lì.',
  ],
};

export const support: Record<Locale, SupportCopy> = { en, it };
