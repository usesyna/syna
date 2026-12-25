// The three "for" pages: the person, the pain, what Syna gives, four product moments and a call to action.
// "Second brain" belongs to the individuals page only.
import type { Locale } from './ui';

export type SegmentKey = 'individuals' | 'companies' | 'teams';
export const segmentKeys: SegmentKey[] = ['individuals', 'companies', 'teams'];

interface Moment { img: string; text: string; alt: string }
interface Action { label: string; href: string }
export interface Segment {
  meta: { title: string; description: string };
  lines: string[];
  lede: string;
  whoLabel: string;
  statement: string;
  givesLines: string[];
  gives: string[];
  momentsLines: string[];
  moments: Moment[];
  ctaLines: string[];
  ctaLede: string;
  primary: Action;
  secondary: Action;
  github: string;
}

const en: Record<SegmentKey, Segment> = {
  individuals: {
    meta: {
      title: 'Syna for individuals · A second brain you host yourself',
      description:
        'Notes, links, mail and code context in one place you run. Claude, ChatGPT, Cursor or a local model read and write in it through MCP.',
    },
    lines: ['A second brain', 'you host yourself.'],
    lede: 'Your notes, links, mail and code context, in one place you run. <strong>Claude, ChatGPT, Cursor or a local model work from it through MCP.</strong>',
    whoLabel: 'Who it is for',
    statement:
      'Developers, writers, researchers and consultants. <strong>People who keep notes in five places</strong> and work with assistants that forget everything between sessions. <strong>And who would rather not put a private archive on someone else’s server.</strong>',
    givesLines: ['One place.', 'Any assistant.'],
    gives: [
      '<strong>Save in two clicks.</strong> With the bookmarklet, or forward an email to your private capture address.',
      '<strong>Bring what you have.</strong> Import Obsidian vaults, Notion exports and Markdown. Folders become pages, wikilinks become links.',
      '<strong>Any assistant.</strong> Claude, ChatGPT, Claude Code, Cursor or any MCP client search and write in your notes, with a token you can limit.',
      '<strong>Your own model.</strong> Claude, OpenAI, or a local one through Ollama or LM Studio. Without a key, pages and full-text search still work.',
    ],
    momentsLines: ['What it looks like.'],
    moments: [
      {
        img: 'editor-page-subpages',
        text: '<strong>Write.</strong> Pages and sub-pages in a block editor, with comments beside the text.',
        alt: 'The Waypoint product brief open in the editor, with sub-pages in the sidebar and a comment thread beside the text.',
      },
      {
        img: 'tokens-level-ceiling',
        text: '<strong>Connect an agent.</strong> Claude, ChatGPT, Claude Code or Cursor. Each one says what it reads and what it can write.',
        alt: 'The Agents and apps settings: Claude Code and a laptop agent that read and write two projects up to Internal, a release notes script that only reads, and a Connect button.',
      },
      {
        img: 'page-history',
        text: '<strong>See what it wrote.</strong> Every agent edit is kept as a version, marked as written by an agent through MCP.',
        alt: 'The versions panel of a page, listing versions written by an agent through MCP on behalf of Maya Rossi.',
      },
      {
        img: 'database-table-relation-rollup-formula',
        text: '<strong>Organise.</strong> Databases with relations, rollups and formulas, for reading lists, projects or anything with columns.',
        alt: 'The Roadmap database as a table, with owners, linked team members, hours and progress.',
      },
    ],
    ctaLines: ['Start on your', 'own machine.'],
    ctaLede: 'Docker Compose on Linux or macOS. About ten minutes with the sample workspace.',
    primary: { label: 'Quick start', href: '/docs/quick-start/' },
    secondary: { label: 'Capture and import', href: '/docs/use/capture-and-import/' },
    github: 'View on GitHub',
  },
  companies: {
    meta: {
      title: 'Syna for companies · AI on your knowledge, on your servers',
      description:
        'A self-hosted workspace with roles, groups and confidentiality levels that search, Ask Syna and MCP all respect. Your model, your infrastructure.',
    },
    lines: ['AI on what you know.', 'On your servers.'],
    lede: 'Pages, databases, chat and imported sources on your own infrastructure. <strong>Everyone sees only what they should, the AI included.</strong>',
    whoLabel: 'Who it is for',
    statement:
      'Firms in regulated or careful sectors, and any company that keeps its knowledge close. <strong>You want AI on internal documents.</strong> You cannot hand every document to every assistant and every employee.',
    givesLines: ['One check.', 'Everywhere.'],
    gives: [
      '<strong>Self-hosted.</strong> Syna runs on your servers with Docker Compose. It sends nothing to its makers and never checks a licence key.',
      '<strong>Levels and clearances.</strong> Every page, row and file has a level. Every person has a clearance, with roles and groups on top.',
      '<strong>One enforcement point.</strong> Search, Ask Syna and MCP go through the same check. Answers cite only what the asker may read.',
      '<strong>Your model, your ceiling.</strong> Claude, OpenAI or a local model. A workspace limit decides the highest level any outside provider may receive.',
    ],
    momentsLines: ['What it looks like.'],
    moments: [
      {
        img: 'confidentiality-levels',
        text: '<strong>Levels.</strong> From Public to Confidential, plus your own. Each shows how many people read it.',
        alt: 'The confidentiality levels in Settings: five levels from Public to Leadership, each with how many people read it.',
      },
      {
        img: 'access-who-sees-what',
        text: '<strong>Who sees what.</strong> Open every project to a person, or only the ones you choose. Before you save, Syna says what changes for them.',
        alt: 'The People and access settings with Lena Fischer open: writes, four projects out of five, and a note that says Lena will no longer see Design System.',
      },
      {
        img: 'search-clearance-B-priya',
        text: '<strong>Same search, other results.</strong> Priya is cleared up to Internal. Restricted pages never reach her, in search or in answers.',
        alt: 'Search results for sync as Priya Nair, cleared up to Internal: 29 results, none above the Internal level.',
      },
      {
        img: 'ask-answer-sources',
        text: '<strong>Answers with sources.</strong> Ask Syna numbers every source it used and lists them under the answer, with the level of each one when it has one.',
        alt: 'Ask Syna answering how sync conflicts are resolved, with numbered references in the text and a list of sources below, each marked Internal.',
      },
      {
        img: 'activity-people-and-agents',
        text: '<strong>A trail.</strong> Agent writes and access changes are logged, with who made them and through which token.',
        alt: 'The workspace activity log, showing only what assistants did: seven changes made by Claude Code for Maya Rossi with an access token, on a page, a whiteboard and the Launch tasks database.',
      },
    ],
    ctaLines: ['Run it where', 'your data lives.'],
    ctaLede: 'Open source under the AGPL-3.0. Read how access works, then install it on your own infrastructure.',
    primary: { label: 'How access works', href: '/docs/concepts/access/' },
    secondary: { label: 'Install', href: '/docs/operate/install/' },
    github: 'View on GitHub',
  },
  teams: {
    meta: {
      title: 'Syna for small tech teams · Docs, tasks and chat in one place',
      description:
        'For product and engineering teams of three to thirty people. Docs, databases, chat and connectors feed one memory that people and agents both use.',
    },
    lines: ['Docs, tasks and talk.', 'One workspace.'],
    lede: 'For product and engineering teams of three to thirty people. <strong>Connectors bring GitHub, Jira, Linear, Confluence and Slack into one memory.</strong>',
    whoLabel: 'Who it is for',
    statement:
      'A wiki, a chat tool, a tracker and a pile of docs. <strong>The context lives in four places,</strong> and every new person and every new agent starts from zero.',
    givesLines: ['One memory.', 'For people and agents.'],
    gives: [
      '<strong>Docs and databases.</strong> Pages, plus board, timeline, calendar and five more views of the same rows.',
      '<strong>Chat beside the work.</strong> Channels, threads, bots and webhooks. Messages link to the pages they are about.',
      '<strong>Connectors.</strong> GitHub, Jira, Linear, Confluence, Slack and Google Drive feed one searchable memory, with rules that file each item.',
      '<strong>Skills.</strong> Write a playbook once. A project admin reviews the diff before a change goes live, and agents connected over MCP get the approved version.',
    ],
    momentsLines: ['What it looks like.'],
    moments: [
      {
        img: 'database-tasks-agent-rows',
        text: '<strong>Plan.</strong> A task database with owners, status and due dates. Agents add rows over MCP.',
        alt: 'The Launch tasks database: twelve tasks with owner, status, due date, priority and who created each one.',
      },
      {
        img: 'database-agent-rows-via',
        text: '<strong>See who wrote it.</strong> A row an agent adds says so, for example “Maya Rossi via Claude Code”: the person it acted for and the client it used.',
        alt: 'A task row in the Launch tasks database, created by Maya Rossi via Claude Code.',
      },
      {
        img: 'chat-channel-thread',
        text: '<strong>Talk.</strong> A channel per project, threads on the side, pages linked inline.',
        alt: 'The #product channel, with messages that link to pages and a thread open on the right.',
      },
      {
        img: 'connection-routing-rules',
        text: '<strong>Route.</strong> Rules send each incoming item to the right project and level.',
        alt: 'Routing rules of a webhook source: items that mention crash or slow go to Engineering at Restricted, contracts go to Leadership.',
      },
      {
        img: 'skill-review-diff',
        text: '<strong>Agree on the playbook.</strong> A skill change waits for review with its diff. Then agents get the new version.',
        alt: 'A change to the Write release notes skill under review: the diff of SKILL.md and an Approve and publish v3 button.',
      },
    ],
    ctaLines: ['Bring the team.', 'Keep the context.'],
    ctaLede: 'Free for any team size. No cap on users, pages or features.',
    primary: { label: 'Install in 5 minutes', href: '/docs/operate/install/' },
    secondary: { label: 'Connectors', href: '/docs/connectors/' },
    github: 'View on GitHub',
  },
};

const it: Record<SegmentKey, Segment> = {
  individuals: {
    meta: {
      title: 'Syna per te · Un secondo cervello che ospiti tu',
      description:
        'Appunti, link, mail e contesto del codice in un posto che gestisci tu. Claude, ChatGPT, Cursor o un modello locale ci leggono e ci scrivono tramite MCP.',
    },
    lines: ['Un secondo cervello', 'che ospiti tu.'],
    lede: 'Appunti, link, mail e contesto del codice, in un posto che gestisci tu. <strong>Claude, ChatGPT, Cursor o un modello locale ci lavorano tramite MCP.</strong>',
    whoLabel: 'Per chi è',
    statement:
      'Sviluppatori, autori, ricercatori e consulenti. <strong>Chi tiene gli appunti in cinque posti diversi</strong> e lavora con assistenti che dimenticano tutto tra una sessione e l’altra. <strong>E preferisce non mettere un archivio privato sul server di qualcun altro.</strong>',
    givesLines: ['Un solo posto.', 'Qualsiasi assistente.'],
    gives: [
      '<strong>Salvi in due clic.</strong> Con il bookmarklet, o inoltrando una mail al tuo indirizzo privato di cattura.',
      '<strong>Porti quello che hai.</strong> Importi vault di Obsidian, export di Notion e Markdown. Le cartelle diventano pagine, i wikilink diventano link.',
      '<strong>Qualsiasi assistente.</strong> Claude, ChatGPT, Claude Code, Cursor o qualsiasi client MCP cercano e scrivono nei tuoi appunti, con un token che puoi limitare.',
      '<strong>Il tuo modello.</strong> Claude, OpenAI, o uno locale con Ollama o LM Studio. Senza chiave, pagine e ricerca testuale funzionano lo stesso.',
    ],
    momentsLines: ['Com’è fatto.'],
    moments: [
      {
        img: 'editor-page-subpages',
        text: '<strong>Scrivi.</strong> Pagine e sottopagine in un editor a blocchi, con i commenti accanto al testo.',
        alt: 'Il brief di prodotto Waypoint aperto nell’editor, con le sottopagine nella barra laterale e un thread di commenti accanto al testo.',
      },
      {
        img: 'tokens-level-ceiling',
        text: '<strong>Collega un agente.</strong> Claude, ChatGPT, Claude Code o Cursor. Di ognuno leggi cosa vede e cosa può scrivere.',
        alt: 'Le impostazioni Agenti e app: Claude Code e un agente sul portatile che leggono e scrivono due progetti fino a Interno, uno script per le note di rilascio che può solo leggere e il pulsante Collega.',
      },
      {
        img: 'page-history',
        text: '<strong>Vedi cosa ha scritto.</strong> Ogni modifica di un agente resta come versione, segnata come scritta da un agente tramite MCP.',
        alt: 'Il pannello delle versioni di una pagina, con le versioni scritte da un agente tramite MCP per conto di Maya Rossi.',
      },
      {
        img: 'database-table-relation-rollup-formula',
        text: '<strong>Organizza.</strong> Database con relazioni, rollup e formule, per letture, progetti o qualsiasi cosa abbia delle colonne.',
        alt: 'Il database Roadmap come tabella, con responsabili, membri del team collegati, ore e avanzamento.',
      },
    ],
    ctaLines: ['Parti dal tuo', 'computer.'],
    ctaLede: 'Docker Compose su Linux o macOS. Una decina di minuti, con lo spazio di esempio.',
    primary: { label: 'Guida rapida', href: '/docs/quick-start/' },
    secondary: { label: 'Cattura e importazione', href: '/docs/use/capture-and-import/' },
    github: 'Vedi su GitHub',
  },
  companies: {
    meta: {
      title: 'Syna per le aziende · L’AI sulla tua conoscenza, sui tuoi server',
      description:
        'Uno spazio di lavoro self-hosted con ruoli, gruppi e livelli di riservatezza rispettati da ricerca, Ask Syna e MCP. Il tuo modello, la tua infrastruttura.',
    },
    lines: ['L’AI su ciò che sai.', 'Sui tuoi server.'],
    lede: 'Pagine, database, chat e fonti importate sulla tua infrastruttura. <strong>Ognuno vede solo ciò che deve vedere, AI compresa.</strong>',
    whoLabel: 'Per chi è',
    statement:
      'Aziende di settori regolamentati o prudenti, e chiunque tenga la propria conoscenza in casa. <strong>Vuoi usare l’AI sui documenti interni.</strong> Non puoi dare ogni documento a ogni assistente e a ogni dipendente.',
    givesLines: ['Un solo controllo.', 'Ovunque.'],
    gives: [
      '<strong>Sui tuoi server.</strong> Syna gira sulla tua infrastruttura con Docker Compose. Non manda nulla a chi lo sviluppa e non controlla chiavi di licenza.',
      '<strong>Livelli e autorizzazioni.</strong> Ogni pagina, riga e file ha un livello. Ogni persona ha un’autorizzazione, con ruoli e gruppi sopra.',
      '<strong>Un solo punto di controllo.</strong> Ricerca, Ask Syna e MCP passano dallo stesso controllo. Le risposte citano solo ciò che chi chiede può leggere.',
      '<strong>Il tuo modello, il tuo limite.</strong> Claude, OpenAI o un modello locale. Un limite dello spazio decide il livello massimo che un fornitore esterno può ricevere.',
    ],
    momentsLines: ['Com’è fatto.'],
    moments: [
      {
        img: 'confidentiality-levels',
        text: '<strong>Livelli.</strong> Da Pubblico a Confidenziale, più quelli che aggiungi tu. Ognuno mostra quante persone lo leggono.',
        alt: 'I livelli di riservatezza nelle impostazioni: cinque livelli da Public a Leadership, ognuno con quante persone lo leggono.',
      },
      {
        img: 'access-who-sees-what',
        text: '<strong>Chi vede cosa.</strong> Apri a una persona tutti i progetti, o solo quelli che scegli. Prima di salvare, Syna dice cosa cambia per lei.',
        alt: 'Le impostazioni Persone e accessi con Lena Fischer aperta: scrive, quattro progetti su cinque, e una nota dice che Lena non vedrà più Design System.',
      },
      {
        img: 'search-clearance-B-priya',
        text: '<strong>Stessa ricerca, altri risultati.</strong> Priya è autorizzata fino a Interno. Le pagine Riservate non le arrivano mai, né nella ricerca né nelle risposte.',
        alt: 'I risultati della ricerca sync per Priya Nair, autorizzata fino a Interno: 29 risultati, nessuno sopra il livello Interno.',
      },
      {
        img: 'ask-answer-sources',
        text: '<strong>Risposte con le fonti.</strong> Ask Syna numera ogni fonte che ha usato e le elenca sotto la risposta, con il livello di ognuna quando ce l’ha.',
        alt: 'Ask Syna risponde su come si risolvono i conflitti di sincronizzazione, con riferimenti numerati nel testo e un elenco di fonti sotto, ognuna a livello Interno.',
      },
      {
        img: 'activity-people-and-agents',
        text: '<strong>Una traccia.</strong> Le scritture degli agenti e i cambi di accesso restano nel registro, con chi li ha fatti e con quale token.',
        alt: 'Il registro attività dello spazio, con le sole azioni degli assistenti: sette modifiche fatte da Claude Code per conto di Maya Rossi con un token di accesso, su una pagina, una lavagna e il database Launch tasks.',
      },
    ],
    ctaLines: ['Dove stanno', 'i tuoi dati.'],
    ctaLede: 'Open source con licenza AGPL-3.0. Leggi come funziona l’accesso, poi installalo sulla tua infrastruttura.',
    primary: { label: 'Come funziona l’accesso', href: '/docs/concepts/access/' },
    secondary: { label: 'Installazione', href: '/docs/operate/install/' },
    github: 'Vedi su GitHub',
  },
  teams: {
    meta: {
      title: 'Syna per i piccoli team tecnici · Documenti, attività e chat insieme',
      description:
        'Per team di prodotto e di sviluppo da tre a trenta persone. Documenti, database, chat e connettori alimentano una memoria che usano persone e agenti.',
    },
    lines: ['Documenti, attività, chat.', 'Un solo spazio.'],
    lede: 'Per team di prodotto e di sviluppo da tre a trenta persone. <strong>I connettori portano GitHub, Jira, Linear, Confluence e Slack in una sola memoria.</strong>',
    whoLabel: 'Per chi è',
    statement:
      'Una wiki, una chat, un tracker e una pila di documenti. <strong>Il contesto vive in quattro posti,</strong> e ogni nuova persona e ogni nuovo agente parte da zero.',
    givesLines: ['Una memoria.', 'Per persone e agenti.'],
    gives: [
      '<strong>Documenti e database.</strong> Pagine, più bacheca, timeline, calendario e altre cinque viste sulle stesse righe.',
      '<strong>La chat accanto al lavoro.</strong> Canali, thread, bot e webhook. I messaggi rimandano alle pagine di cui parlano.',
      '<strong>Connettori.</strong> GitHub, Jira, Linear, Confluence, Slack e Google Drive alimentano una memoria in cui cercare, con regole che archiviano ogni elemento.',
      '<strong>Skills.</strong> Scrivi un manuale una volta. L’amministratore del progetto rivede le differenze prima che una modifica entri in uso, e gli agenti collegati via MCP ricevono la versione approvata.',
    ],
    momentsLines: ['Com’è fatto.'],
    moments: [
      {
        img: 'database-tasks-agent-rows',
        text: '<strong>Pianifica.</strong> Un database di attività con responsabili, stato e scadenze. Gli agenti aggiungono righe via MCP.',
        alt: 'Il database Launch tasks: dodici attività con responsabile, stato, scadenza, priorità e chi ha creato ognuna.',
      },
      {
        img: 'database-agent-rows-via',
        text: '<strong>Vedi chi l’ha scritta.</strong> Una riga aggiunta da un agente lo dice, per esempio “Maya Rossi via Claude Code”: la persona per cui ha agito e il client che ha usato.',
        alt: 'Una riga di attività nel database Launch tasks, creata da Maya Rossi via Claude Code.',
      },
      {
        img: 'chat-channel-thread',
        text: '<strong>Parla.</strong> Un canale per progetto, i thread di lato, le pagine collegate nel testo.',
        alt: 'Il canale #product, con messaggi che rimandano alle pagine e un thread aperto sulla destra.',
      },
      {
        img: 'connection-routing-rules',
        text: '<strong>Instrada.</strong> Le regole mandano ogni elemento in arrivo nel progetto e al livello giusti.',
        alt: 'Le regole di instradamento di una fonte webhook: gli elementi che parlano di crash o lentezza vanno in Engineering a livello Restricted, i contratti in Leadership.',
      },
      {
        img: 'skill-review-diff',
        text: '<strong>Mettetevi d’accordo sul manuale.</strong> Una modifica a una skill aspetta la revisione con le sue differenze. Poi gli agenti ricevono la nuova versione.',
        alt: 'Una modifica alla skill Write release notes in revisione: le differenze di SKILL.md e il pulsante per approvare e pubblicare la v3.',
      },
    ],
    ctaLines: ['Porta il team.', 'Tieni il contesto.'],
    ctaLede: 'Gratis per team di qualsiasi dimensione. Nessun tetto a utenti, pagine o funzioni.',
    primary: { label: 'Installa in 5 minuti', href: '/docs/operate/install/' },
    secondary: { label: 'Connettori', href: '/docs/connectors/' },
    github: 'Vedi su GitHub',
  },
};

export const segments: Record<Locale, Record<SegmentKey, Segment>> = { en, it };
