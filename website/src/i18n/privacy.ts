// Privacy notice of usesyna.com (GDPR, articles 13 and 14). It covers the waitlist and the visit statistics.
import type { Locale } from './ui';
import { privacyEmail } from '../config';

const mail = `<a href="mailto:${privacyEmail}">${privacyEmail}</a>`;

const en = {
  meta: {
    title: 'Privacy notice · Syna',
    description: 'What usesyna.com collects, why, where it is stored, for how long, and how to have it deleted.',
  },
  lines: ['Privacy notice.'],
  updated: 'Last updated 31 December 2026.',
  intro:
    'This page explains what this website collects about you and what happens to it. The Syna software you install on your own server is a different matter: the data in it is yours and is not sent to its makers. The app for phones is described below.',
  sections: [
    {
      h: 'Who is responsible',
      p: [
        `The controller is Gabriele Partiti, a private individual based in Italy. For anything about your data, write to ${mail}.`,
      ],
    },
    {
      h: 'What is collected',
      p: ['Besides the visit statistics described below, only what you send with the managed cloud waitlist form:'],
      list: [
        'your email address;',
        'your name and team size, if you give them;',
        'the language of the page you used (English or Italian);',
        'the date and time you joined, and the time you gave consent;',
        'a salted hash of your IP address, recorded for each submission the server processes, even when the entry is refused, and used only to limit repeated attempts. The address itself is not stored. Hashes older than 24 hours are deleted when the server processes the next submission, from anyone.',
      ],
    },
    {
      h: 'Why, and on what legal basis',
      p: [
        'The only purpose is to tell you about the managed cloud for Syna, by email, when there is news. The legal basis is your consent (GDPR article 6(1)(a)), given with the checkbox on the form. The IP hash serves to protect the form from abuse, a legitimate interest (article 6(1)(f)).',
        'Your data is not sold, not shared for marketing, and not used for profiling.',
      ],
    },
    {
      h: 'Where it is stored',
      p: [
        'The waitlist is stored in Cloudflare D1, a database run by Cloudflare, Inc., which acts as a processor under its data processing agreement. Cloudflare may process data outside the European Union, covered by the EU-US Data Privacy Framework and standard contractual clauses.',
      ],
    },
    {
      h: 'How long it is kept',
      p: [
        'Until the managed cloud launches and you have been told, or until you withdraw consent, whichever comes first. In any case no longer than 24 months from the day you joined.',
      ],
    },
    {
      h: 'Your rights',
      p: [
        `You can ask to see your data, correct it, or have it deleted, and you can withdraw consent at any time, with the same effect as deletion. Write to ${mail}. Withdrawing consent does not affect what happened before.`,
        'You can also complain to a data protection authority. In Italy that is the <a href="https://www.garanteprivacy.it/" rel="noopener">Garante per la protezione dei dati personali</a>.',
      ],
    },
    {
      id: 'cookies',
      h: 'Cookies and statistics',
      p: [
        'This site sets no cookies and does not track you across sites. Two settings may be kept in your browser, and are never sent anywhere: the light or dark theme of the documentation, and your answer about recordings.',
        'Visits are counted with Umami, open source software we run on our own server at stats.claudetorino.dev. For each page it records the address, the site you came from, the language, the screen size, the kind of browser and device, and the country. It uses no cookies, it does not store your IP address and it does not follow you across sites. The legal basis is our legitimate interest in knowing which pages are read (GDPR article 6(1)(f)).',
        'If you agree, Umami also records some visits on the same server: the pages as they were shown, scrolling, clicks and mouse movements, for five minutes at most, to see where the site is unclear. What you type in a field is hidden before it leaves your browser. The legal basis is your consent (GDPR article 6(1)(a)). Without a yes the recorder is not even loaded, and a browser that asks not to be tracked is taken as a no. Recordings are deleted within 12 months.',
        'Your answer is kept for six months, then we ask again. You can change it whenever you want: <button type="button" class="as-link" data-ask-recording>choose again</button>.',
        'Cloudflare, which serves this site, also counts visits with its Web Analytics, without cookies. It reports aggregate figures, such as page views and countries.',
      ],
    },
    {
      h: 'The app for iPhone, iPad and Android',
      p: [
        'The app talks to the Syna server you choose. Your pages, messages and files stay between your device and that server, whose owner is responsible for them. The app has no advertising, no analytics and no tracking.',
        'If you turn on notifications, your server encrypts each one for your device and sends it through push.usesyna.com, a service we run on Cloudflare, which hands it to Apple or Google. We cannot read it, and we keep no list of devices or servers. To prevent abuse, network addresses and hashes of servers and devices are held for about a minute. With notifications off, nothing passes through us.',
      ],
    },
    {
      h: 'Changes',
      p: ['If this notice changes, the new version is published on this page with a new date.'],
    },
  ],
};

export type PrivacyCopy = typeof en;

const it: PrivacyCopy = {
  meta: {
    title: 'Informativa privacy · Syna',
    description: 'Cosa raccoglie usesyna.com, perché, dove lo conserva, per quanto tempo e come farlo cancellare.',
  },
  lines: ['Informativa privacy.'],
  updated: 'Ultimo aggiornamento: 31 dicembre 2026.',
  intro:
    'Questa pagina spiega cosa raccoglie questo sito su di te e cosa succede a quei dati. Il software Syna che installi sul tuo server è un’altra cosa: i dati che contiene sono tuoi e non vengono mandati a chi lo sviluppa. L’app per telefoni è descritta più sotto.',
  sections: [
    {
      h: 'Chi è il titolare',
      p: [
        `Il titolare del trattamento è Gabriele Partiti, persona fisica residente in Italia. Per qualsiasi domanda sui tuoi dati scrivi a ${mail}.`,
      ],
    },
    {
      h: 'Cosa viene raccolto',
      p: ['Oltre alle statistiche delle visite descritte più sotto, solo ciò che invii con il modulo della lista d’attesa del cloud gestito:'],
      list: [
        'il tuo indirizzo email;',
        'il tuo nome e la dimensione del team, se li indichi;',
        'la lingua della pagina che hai usato (inglese o italiano);',
        'la data e l’ora dell’iscrizione e del consenso;',
        'un hash con sale del tuo indirizzo IP, registrato per ogni invio che il server elabora, anche quando l’iscrizione viene rifiutata, e usato solo per limitare i tentativi ripetuti. L’indirizzo non viene salvato. Gli hash più vecchi di 24 ore vengono cancellati quando il server elabora l’invio successivo, da parte di chiunque.',
      ],
    },
    {
      h: 'Perché, e su quale base giuridica',
      p: [
        'L’unico scopo è avvisarti via email del cloud gestito di Syna, quando ci sono novità. La base giuridica è il tuo consenso (art. 6, par. 1, lett. a GDPR), dato con la casella del modulo. L’hash dell’IP serve a proteggere il modulo dagli abusi, un legittimo interesse (art. 6, par. 1, lett. f).',
        'I tuoi dati non vengono venduti, non vengono ceduti per marketing e non servono a profilarti.',
      ],
    },
    {
      h: 'Dove sono conservati',
      p: [
        'La lista d’attesa è conservata in Cloudflare D1, un database gestito da Cloudflare, Inc., che agisce come responsabile del trattamento secondo il suo accordo sul trattamento dei dati. Cloudflare può trattare dati fuori dall’Unione europea, con le garanzie del Data Privacy Framework UE-USA e delle clausole contrattuali standard.',
      ],
    },
    {
      h: 'Per quanto tempo',
      p: [
        'Fino al lancio del cloud gestito e al relativo avviso, oppure fino a quando revochi il consenso, se avviene prima. In ogni caso non oltre 24 mesi dall’iscrizione.',
      ],
    },
    {
      h: 'I tuoi diritti',
      p: [
        `Puoi chiedere di vedere i tuoi dati, correggerli o cancellarli, e puoi revocare il consenso in qualsiasi momento, con lo stesso effetto della cancellazione. Scrivi a ${mail}. La revoca non tocca quanto avvenuto prima.`,
        'Puoi anche presentare reclamo al <a href="https://www.garanteprivacy.it/" rel="noopener">Garante per la protezione dei dati personali</a>.',
      ],
    },
    {
      id: 'cookies',
      h: 'Cookie e statistiche',
      p: [
        'Questo sito non imposta cookie e non ti traccia tra un sito e l’altro. Due impostazioni possono restare nel tuo browser, e non vengono inviate da nessuna parte: il tema chiaro o scuro della documentazione e la tua risposta sulle registrazioni.',
        'Le visite sono contate con Umami, un software open source che gestiamo su un nostro server, stats.claudetorino.dev. Per ogni pagina registra l’indirizzo, il sito da cui arrivi, la lingua, la dimensione dello schermo, il tipo di browser e di dispositivo e il paese. Non usa cookie, non salva il tuo indirizzo IP e non ti segue tra un sito e l’altro. La base giuridica è il nostro legittimo interesse a sapere quali pagine vengono lette (art. 6, par. 1, lett. f GDPR).',
        'Se dici di sì, sullo stesso server Umami registra anche alcune visite: le pagine così come sono state mostrate, lo scorrimento, i clic e i movimenti del mouse, per cinque minuti al massimo, per capire dove il sito non è chiaro. Quello che scrivi in un campo viene nascosto prima di lasciare il tuo browser. La base giuridica è il tuo consenso (art. 6, par. 1, lett. a GDPR). Senza un sì il registratore non viene nemmeno caricato, e un browser che chiede di non essere tracciato vale come un no. Le registrazioni vengono cancellate entro 12 mesi.',
        'La tua risposta vale sei mesi, poi te lo chiediamo di nuovo. Puoi cambiarla quando vuoi: <button type="button" class="as-link" data-ask-recording>scegli di nuovo</button>.',
        'Anche Cloudflare, che distribuisce questo sito, conta le visite con la sua Web Analytics, senza cookie. Fornisce dati aggregati, come pagine viste e paesi.',
      ],
    },
    {
      h: 'L’app per iPhone, iPad e Android',
      p: [
        'L’app parla con il server Syna che scegli tu. Pagine, messaggi e file restano tra il tuo dispositivo e quel server, di cui è responsabile chi lo gestisce. L’app non ha pubblicità, statistiche o tracciamento.',
        'Se attivi le notifiche, il tuo server cifra ognuna per il tuo dispositivo e la manda attraverso push.usesyna.com, un servizio che gestiamo su Cloudflare e che la consegna ad Apple o Google. Noi non possiamo leggerla e non teniamo elenchi di dispositivi o server. Per evitare abusi, gli indirizzi di rete e le impronte di server e dispositivi restano in memoria per circa un minuto. Con le notifiche spente, da noi non passa nulla.',
      ],
    },
    {
      h: 'Modifiche',
      p: ['Se questa informativa cambia, la nuova versione viene pubblicata in questa pagina con una nuova data.'],
    },
  ],
};

export const privacy: Record<Locale, PrivacyCopy> = { en, it };
