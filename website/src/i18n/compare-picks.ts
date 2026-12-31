// When to pick the other tool and when to pick Syna, for each comparison, and the questions people
// ask about it. Every line follows from a cell of src/data/compare.json or from a page of the
// documentation: change them together.
import type { Locale } from './ui';

export interface Pick { description: string; them: string[]; us: string[]; questions?: [string, string][] }

const en: Record<string, Pick> = {
  Notion: {
    description: 'Compare Notion and Syna on self-hosting, team chat, databases, MCP, AI costs and import. When to pick each, with a source for every cell.',
    them: ['You want a hosted service, with no server to run.', 'You depend on its integrations, its templates or its large ecosystem.', 'You want the more polished product today.'],
    us: ['You want your workspace on your own server, under an open source licence.', 'You want docs, databases and team chat in one app.', 'You want AI with your own key or a local model, and agents that reach only what you allow.'],
    questions: [
      ['Can I host Notion on my own server?', 'No. Notion is a cloud service and offers no self-hosted edition. Syna is an open source alternative that runs on your server with Docker Compose.'],
      ['Can I move from Notion to Syna?', 'Yes. Export from Notion as "Markdown &amp; CSV" and import the ZIP. Pages keep their structure and databases become databases. You see what will be skipped before anything is created. See <a href="/docs/guides/replace-notion-and-slack/">how to move from Notion and Slack</a>, with the times we measured.'],
      ['Is Syna free?', 'Yes. It is under the AGPL-3.0, with every feature included and no limit on users. You pay for your server and, if you use one, for your AI provider.'],
    ],
  },
  Slack: {
    description: 'Compare Slack and Syna on self-hosting, message history, wiki, databases, MCP and AI. When to pick each, with a source for every cell.',
    them: ['Chat is all you need, and you want the most mature one.', 'You depend on apps from its marketplace.', 'You want a hosted service, with huddles built in.'],
    us: ['You want chat next to a wiki and databases with relations.', 'You want your messages on your own server.', 'You want a free version that keeps your whole history searchable.'],
    questions: [
      ['Can I host Slack on my own server?', 'No. Slack is a cloud service only. Syna is an open source alternative that runs on your server, with channels, direct messages and threads.'],
      ['Can I bring my Slack history into Syna?', 'Yes. Import the official Slack export: authors, dates, threads, reactions and up to 100 pins per channel are kept. See <a href="/docs/admin/slack-history/">Import the history of Slack</a>.'],
      ['Does Syna have calls?', 'It has no calls of its own. A call opens in Jitsi, in your own video room or in Google Meet.'],
    ],
  },
  Huly: {
    description: 'Huly’s main repository is frozen. Compare it with Syna on chat, databases, MCP, AI and self-hosting, with a source for every cell.',
    them: ['You need a CRM and HR tools in the same platform.', 'You accept a repository that is frozen.'],
    us: ['You want a project that is under active development.', 'You want an official MCP server for your agents.', 'You want confidentiality levels, and answers with sources.'],
  },
  AFFiNE: {
    description: 'Compare AFFiNE and Syna on self-hosting limits, team chat, databases, MCP that writes and AI with your key. A source for every cell.',
    them: ['You think on a canvas that merges docs and whiteboard.', 'You want a local-first app.', 'You prefer the MIT licence of its community edition.'],
    us: ['You want team chat next to your docs.', 'You want agents that write, not only read, through MCP.', 'You have more than 10 people and want no paid licence.'],
  },
  AppFlowy: {
    description: 'Compare the free self-hosted AppFlowy and Syna: users, open server code, team chat, databases, MCP and AI. A source for every cell.',
    them: ['You want native desktop and mobile apps today.', 'You work alone, or with up to three guests.'],
    us: ['You want a server whose code is fully open.', 'You want team chat, and no paid licence for more users.', 'You want an MCP server included in the free version.'],
  },
  Anytype: {
    description: 'Compare Anytype and Syna: local-first and encrypted, or a team server with roles, connectors, MCP and AI. A source for every cell.',
    them: ['You want end-to-end encryption.', 'You want a private vault that works local-first.'],
    us: ['You want a team workspace on a server, with roles and confidentiality levels.', 'You want connectors and AI answers with sources.', 'You want an OSI-approved open source licence.'],
  },
  Outline: {
    description: 'Compare Outline and Syna on licence, databases, team chat, MCP and what AI costs on your own server. A source for every cell.',
    them: ['You only need a wiki, and you want a very fast one.', 'You want a product with paid support.'],
    us: ['You want databases and team chat next to the wiki.', 'You want AI answers without a paid tier.', 'You want an OSI-approved open source licence.'],
  },
  Docmost: {
    description: 'Compare Docmost and Syna on what works without a paid licence: databases, AI, MCP, page permissions and chat. A source for every cell.',
    them: ['You only need a clean wiki that is simple to deploy.'],
    us: ['You want databases, AI, MCP and page permissions without a paid licence.', 'You want team chat next to your docs.'],
  },
  Mattermost: {
    description: 'Compare Mattermost and Syna on chat, wiki, databases, message history and MCP for outside agents. A source for every cell.',
    them: ['Chat is what you need, for a large organisation.', 'You need its compliance and high availability options.'],
    us: ['You want a wiki and databases in the same app as chat.', 'You want no cap on message history.', 'You want outside agents to connect through MCP without an Enterprise plan.', 'You want connectors that feed one shared memory.'],
  },
};

const it: Record<string, Pick> = {
  Notion: {
    description: 'Notion e Syna a confronto su self-hosting, chat, database, MCP, costi dell’AI e importazione. Quando scegliere l’uno o l’altro, con le fonti.',
    them: ['Vuoi un servizio già ospitato, senza un server da gestire.', 'Ti servono le sue integrazioni, i suoi modelli o il suo ecosistema.', 'Vuoi il prodotto più rifinito di oggi.'],
    us: ['Vuoi il tuo spazio di lavoro sul tuo server, con una licenza open source.', 'Vuoi documenti, database e chat di team in un’unica app.', 'Vuoi l’AI con la tua chiave o con un modello locale, e agenti che arrivano solo dove decidi tu.'],
    questions: [
      ['Posso installare Notion sul mio server?', 'No. Notion è un servizio cloud e non ha un’edizione da ospitare in proprio. Syna è un’alternativa open source che gira sul tuo server con Docker Compose.'],
      ['Posso passare da Notion a Syna?', 'Sì. Esporta da Notion in formato "Markdown &amp; CSV" e importa lo ZIP. Le pagine mantengono la struttura e i database restano database. Prima di creare qualcosa vedi cosa verrà saltato. Guarda <a href="/docs/guides/replace-notion-and-slack/">come si passa da Notion e Slack</a>, con i tempi che abbiamo misurato (in inglese).'],
      ['Syna è gratis?', 'Sì. È sotto AGPL-3.0, con tutte le funzioni incluse e senza limiti di utenti. Paghi il tuo server e, se ne usi uno, il tuo fornitore AI.'],
    ],
  },
  Slack: {
    description: 'Slack e Syna a confronto su self-hosting, cronologia, wiki, database, MCP e AI. Quando scegliere l’uno o l’altro, con le fonti.',
    them: ['Ti basta la chat, e vuoi la più matura.', 'Ti servono le app del suo marketplace.', 'Vuoi un servizio già ospitato, con le chiamate integrate.'],
    us: ['Vuoi la chat accanto a una wiki e a database con relazioni.', 'Vuoi i tuoi messaggi sul tuo server.', 'Vuoi una versione gratuita in cui tutta la cronologia si può cercare.'],
    questions: [
      ['Posso installare Slack sul mio server?', 'No. Slack è solo un servizio cloud. Syna è un’alternativa open source che gira sul tuo server, con canali, messaggi diretti e discussioni.'],
      ['Posso portare in Syna la cronologia di Slack?', 'Sì. Importi l’esportazione ufficiale di Slack: autori, date, discussioni, reazioni e fino a 100 messaggi fissati per canale restano. Guarda <a href="/docs/admin/slack-history/">come si importa da Slack</a> (in inglese).'],
      ['Syna ha le chiamate?', 'Non ha chiamate proprie. Una chiamata si apre in Jitsi, nella tua stanza video o in Google Meet.'],
    ],
  },
  Huly: {
    description: 'Il repository principale di Huly è congelato. Confronto con Syna su chat, database, MCP, AI e self-hosting, con una fonte per ogni cella.',
    them: ['Ti servono CRM e strumenti HR nella stessa piattaforma.', 'Accetti un repository congelato.'],
    us: ['Vuoi un progetto sviluppato attivamente.', 'Vuoi un server MCP ufficiale per i tuoi agenti.', 'Vuoi livelli di riservatezza, e risposte con le fonti.'],
  },
  AFFiNE: {
    description: 'AFFiNE e Syna a confronto su limiti del self-hosting, chat di team, database, MCP che scrive e AI con la tua chiave. Con le fonti.',
    them: ['Ragioni su una tela che unisce documenti e lavagna.', 'Vuoi un’app local-first.', 'Preferisci la licenza MIT della sua edizione community.'],
    us: ['Vuoi la chat di team accanto ai documenti.', 'Vuoi agenti che tramite MCP scrivono, oltre a leggere.', 'Siete più di 10 e non volete una licenza a pagamento.'],
  },
  AppFlowy: {
    description: 'AppFlowy gratuito in self-hosting e Syna a confronto: utenti, codice del server, chat, database, MCP e AI. Con le fonti.',
    them: ['Vuoi oggi app native per desktop e telefono.', 'Lavori da solo, o con tre ospiti al massimo.'],
    us: ['Vuoi un server con il codice tutto aperto.', 'Vuoi la chat di team, e nessuna licenza a pagamento per avere più utenti.', 'Vuoi un server MCP incluso nella versione gratuita.'],
  },
  Anytype: {
    description: 'Anytype e Syna a confronto: local-first e cifrato, oppure un server di team con ruoli, connettori, MCP e AI. Con le fonti.',
    them: ['Vuoi la cifratura end-to-end.', 'Vuoi un archivio personale che funziona local-first.'],
    us: ['Vuoi uno spazio di team su un server, con ruoli e livelli di riservatezza.', 'Vuoi connettori e risposte AI con le fonti.', 'Vuoi una licenza open source approvata da OSI.'],
  },
  Outline: {
    description: 'Outline e Syna a confronto su licenza, database, chat, MCP e quanto costa l’AI sul tuo server. Una fonte per ogni cella.',
    them: ['Ti serve solo una wiki, e la vuoi molto veloce.', 'Vuoi un prodotto con assistenza a pagamento.'],
    us: ['Vuoi database e chat di team accanto alla wiki.', 'Vuoi risposte AI senza un piano a pagamento.', 'Vuoi una licenza open source approvata da OSI.'],
  },
  Docmost: {
    description: 'Docmost e Syna a confronto su cosa funziona senza licenza a pagamento: database, AI, MCP, permessi e chat. Con le fonti.',
    them: ['Ti serve solo una wiki pulita e semplice da installare.'],
    us: ['Vuoi database, AI, MCP e permessi sulle pagine senza una licenza a pagamento.', 'Vuoi la chat di team accanto ai documenti.'],
  },
  Mattermost: {
    description: 'Mattermost e Syna a confronto su chat, wiki, database, cronologia dei messaggi e MCP per agenti esterni. Con le fonti.',
    them: ['Ti serve la chat, per una grande organizzazione.', 'Ti servono le sue opzioni di compliance e alta disponibilità.'],
    us: ['Vuoi wiki e database nella stessa app della chat.', 'Non vuoi limiti sulla cronologia dei messaggi.', 'Vuoi collegare agenti esterni con MCP senza un piano Enterprise.', 'Vuoi connettori che alimentano una memoria comune.'],
  },
};

export const picks: Record<Locale, Record<string, Pick>> = { en, it };
