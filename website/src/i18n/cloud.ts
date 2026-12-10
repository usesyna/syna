// Words of the managed cloud waitlist page and of the privacy notice.
import type { Locale } from './ui';

const en = {
  meta: {
    title: 'Syna managed cloud · Waitlist',
    description: 'A managed cloud for Syna is not available. Join the waitlist and you will get one email when there is news.',
  },
  eyebrow: 'Managed cloud',
  lines: ['Not available yet.'],
  lede: 'Syna runs on your own server today. A hosted version, run for you, does not exist. <strong>Join the waitlist and I will write when I know more.</strong> No promises beyond that.',
  points: [
    '<strong>One email, when there is news.</strong> No newsletter, no tracking pixels.',
    '<strong>You can leave any time.</strong> Write to the privacy address and your entry is deleted.',
    '<strong>Want it today?</strong> Self-hosting is free, with every feature. <a href="/docs/operate/install/">Install guide</a>.',
  ],
  form: {
    title: 'Join the waitlist',
    email: 'Email',
    name: 'Name',
    optional: 'optional',
    teamSize: 'Team size',
    sizes: [
      ['', 'Choose'],
      ['just-me', 'Just me'],
      ['2-10', '2 to 10'],
      ['11-50', '11 to 50'],
      ['51-250', '51 to 250'],
      ['250+', 'More than 250'],
    ],
    consent: 'I agree that my email and the details above are stored to tell me about the managed cloud, as the <a href="/privacy/">privacy notice</a> describes.',
    honeypot: 'Leave this field empty',
    submit: 'Join the waitlist',
    sending: 'Sending…',
    success: 'You are on the list. I will write when there is news.',
    errors: {
      invalid_email: 'That email address does not look right.',
      consent_required: 'Please tick the box so I may store your address.',
      rate_limited: 'Too many attempts from this network. Please try again in an hour.',
      generic: 'Something went wrong. Please try again later.',
    },
  },
};

export type CloudCopy = typeof en;

const it: CloudCopy = {
  meta: {
    title: 'Syna cloud gestito · Lista d’attesa',
    description: 'Un cloud gestito per Syna per ora non esiste. Iscriviti alla lista d’attesa e riceverai una email quando ci saranno novità.',
  },
  eyebrow: 'Cloud gestito',
  lines: ['Non ancora disponibile.'],
  lede: 'Oggi Syna gira sul tuo server. Una versione ospitata, gestita per te, non esiste. <strong>Iscriviti alla lista d’attesa e ti scrivo quando ne so di più.</strong> Nessuna promessa oltre a questa.',
  points: [
    '<strong>Una email, quando ci sono novità.</strong> Niente newsletter, niente pixel di tracciamento.',
    '<strong>Puoi uscire quando vuoi.</strong> Scrivi all’indirizzo per la privacy e la tua iscrizione viene cancellata.',
    '<strong>Lo vuoi oggi?</strong> Il self-hosting è gratis, con tutte le funzioni. <a href="/docs/operate/install/">Guida all’installazione</a> (in inglese).',
  ],
  form: {
    title: 'Iscriviti alla lista d’attesa',
    email: 'Email',
    name: 'Nome',
    optional: 'facoltativo',
    teamSize: 'Dimensione del team',
    sizes: [
      ['', 'Scegli'],
      ['just-me', 'Solo io'],
      ['2-10', 'Da 2 a 10'],
      ['11-50', 'Da 11 a 50'],
      ['51-250', 'Da 51 a 250'],
      ['250+', 'Più di 250'],
    ],
    consent: 'Accetto che la mia email e i dati qui sopra vengano conservati per avvisarmi del cloud gestito, come descritto nell’<a href="/it/privacy/">informativa privacy</a>.',
    honeypot: 'Lascia vuoto questo campo',
    submit: 'Iscriviti',
    sending: 'Invio…',
    success: 'Sei in lista. Ti scrivo quando ci sono novità.',
    errors: {
      invalid_email: 'Questo indirizzo email non sembra corretto.',
      consent_required: 'Spunta la casella, così posso conservare il tuo indirizzo.',
      rate_limited: 'Troppi tentativi da questa rete. Riprova tra un’ora.',
      generic: 'Qualcosa è andato storto. Riprova più tardi.',
    },
  },
};

export const cloud: Record<Locale, CloudCopy> = { en, it };
