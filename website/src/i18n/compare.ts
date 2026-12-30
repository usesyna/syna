// Words of the comparison page. The data lives in src/data/compare.json (one cell per product and
// column: value, note, source). Values, taglines and summaries are translated here for Italian;
// the notes of single cells are in compare-notes.ts.
import type { Locale } from './ui';

const en = {
  meta: {
    title: 'Self-hosted alternatives to Notion and Slack, compared · Syna',
    description:
      'Syna next to Notion, Slack, Huly, AFFiNE, AppFlowy, Anytype, Outline, Docmost and Mattermost: hosting, licence, chat, MCP and limits, with a source for each cell.',
  },
  lines: ['Syna and the', 'tools you know.'],
  lede: 'Nine tools teams pick for docs, chat or both. <strong>Every cell links to where it was checked.</strong> What we could not confirm says unknown.',
  asOf: (date: string) => `Checked in ${date}. Products change, so a cell may be out of date.`,
  diffLabel: 'Where Syna is different',
  diff:
    'Docs, databases and team chat in one app you host. <strong>An MCP server that applies the same confidentiality levels as search,</strong> with tokens limited to projects and a maximum level, that reads and writes pages, databases, chat, files and skills. <strong>Free under the AGPL-3.0, with no paid tier.</strong>',
  mcpNote:
    'Having an MCP server is not rare any more: Notion, Slack, Outline, Docmost, AFFiNE, AppFlowy and Mattermost ship official ones. The difference is what it respects and what it can reach.',
  freeLines: ['What you get', 'without paying.'],
  freeLede: 'The free edition of each tool you can host yourself.',
  freeLabel: 'What the free, self-hosted edition of each tool includes',
  tableLines: ['Side by side.'],
  tableLabel: 'Syna compared with nine other tools',
  product: 'Product',
  scrollHint: 'Scroll sideways to see every column.',
  detailLines: ['One by one.'],
  better: 'What it does better, and where Syna differs',
  sourcesLines: ['Sources.'],
  sourcesLede: 'The pages each cell was checked against.',
  source: 'Source',
  cta: 'Read the docs',
  versus: {
    title: (name: string) => `Syna vs ${name}`,
    lines: (name: string) => ['Syna vs', `${name}.`],
    metaTitle: (name: string) => `Syna vs ${name}: an open source, self-hosted alternative`,
    metaDescription: (name: string, date: string) =>
      `Syna and ${name} side by side: hosting, licence, docs, databases, chat, MCP server, AI and limits. Checked in ${date}, with a source for every cell.`,
    differ: (name: string) => `${name} or Syna?`,
    pick: (name: string) => `Pick ${name} if`,
    questions: 'Questions.',
    feature: 'Feature',
    others: 'Other comparisons',
    all: 'All nine in one table',
  },
  values: { 'yes, reads only': 'yes, reads only by default' } as Record<string, string>,
  columns: {} as Record<string, string>,
  taglines: {} as Record<string, string>,
  summaries: {} as Record<string, string>,
};

export type CompareCopy = typeof en;

const it: CompareCopy = {
  meta: {
    title: 'Alternative self-hosted a Notion e Slack a confronto · Syna',
    description:
      'Syna accanto a Notion, Slack, Huly, AFFiNE, AppFlowy, Anytype, Outline, Docmost e Mattermost: hosting, licenza, chat, MCP e limiti, con una fonte per ogni cella.',
  },
  lines: ['Syna e gli strumenti', 'che conosci.'],
  lede: 'Nove strumenti che i team scelgono per documenti, chat o entrambi. <strong>Ogni cella rimanda a dove è stata verificata.</strong> Quello che non abbiamo potuto confermare è segnato come non noto.',
  asOf: (date: string) => `Verificato a ${date}. I prodotti cambiano, quindi qualche cella potrebbe non essere aggiornata.`,
  diffLabel: 'Dove Syna è diverso',
  diff:
    'Documenti, database e chat di team in un’unica app che ospiti tu. <strong>Un server MCP che applica gli stessi livelli di riservatezza della ricerca,</strong> con token limitati a progetti e a un livello massimo, che legge e scrive pagine, database, chat, file e skills. <strong>Gratis con licenza AGPL-3.0, senza piani a pagamento.</strong>',
  mcpNote:
    'Avere un server MCP non è più raro: Notion, Slack, Outline, Docmost, AFFiNE, AppFlowy e Mattermost ne hanno uno ufficiale. La differenza è cosa rispetta e cosa può raggiungere.',
  freeLines: ['Cosa hai', 'senza pagare.'],
  freeLede: 'L’edizione gratuita degli strumenti che puoi ospitare tu.',
  freeLabel: 'Cosa include l’edizione gratuita e self-hosted di ogni strumento',
  tableLines: ['Uno accanto all’altro.'],
  tableLabel: 'Syna a confronto con altri nove strumenti',
  product: 'Prodotto',
  scrollHint: 'Scorri di lato per vedere tutte le colonne.',
  detailLines: ['Uno per uno.'],
  better: 'Cosa fa meglio, e dove Syna è diverso',
  sourcesLines: ['Fonti.'],
  sourcesLede: 'Le pagine su cui è stata verificata ogni cella.',
  source: 'Fonte',
  cta: 'Leggi la documentazione',
  versus: {
    title: (name) => `Syna e ${name} a confronto`,
    lines: (name) => ['Syna e', `${name}.`],
    metaTitle: (name) => `Syna e ${name} a confronto: alternativa open source`,
    metaDescription: (name, date) =>
      `Syna e ${name} fianco a fianco: hosting, licenza, documenti, database, chat, server MCP, AI e limiti. Verificato a ${date}, con una fonte per ogni cella.`,
    differ: (name) => `${name} o Syna?`,
    pick: (name) => `Scegli ${name} se`,
    questions: 'Domande.',
    feature: 'Funzione',
    others: 'Altri confronti',
    all: 'Tutti e nove in una tabella',
  },
  values: {
    yes: 'sì',
    no: 'no',
    partial: 'in parte',
    unknown: 'non noto',
    proprietary: 'proprietaria',
    'paid add-on': 'a pagamento',
    paid: 'a pagamento',
    'yes, reads only': 'sì, di base solo lettura',
    'paid features': 'funzioni a pagamento',
    'yes, remote': 'sì, remoto',
    'yes, local': 'sì, locale',
    'yes, with own key': 'sì, con la tua chiave',
    'yes, local models': 'sì, modelli locali',
    none: 'nessuno',
    'none documented': 'nessuno documentato',
    'n/a': 'non applicabile',
    '10 seats': '10 posti',
    '1 seat + 3 guests': '1 posto + 3 ospiti',
    'Entry: 10,000 messages': 'Entry: 10.000 messaggi',
    'AGPL-3.0 or commercial': 'AGPL-3.0 o commerciale',
  },
  columns: {
    self_host: 'Self-hosting',
    license: 'Licenza open source',
    docs: 'Documenti / wiki',
    databases: 'Database con relazioni',
    chat: 'Chat di team',
    mcp: 'Server MCP ufficiale',
    ai_permissions: 'Livelli di permesso applicati alle risposte AI',
    connectors: 'Connettori che alimentano una memoria comune',
    ai: 'AI integrata',
    public: 'Pagine / siti pubblici',
    free_limits: 'Limiti del self-hosting gratuito',
  },
  taglines: {
    Syna: 'Spazio di lavoro open source e self-hosted: wiki, database, chat di team e AI con fonti citate su tutto ciò che sa il tuo team.',
    Notion: 'Spazio di lavoro proprietario con documenti, database e un assistente AI, solo in cloud.',
    Slack: 'Chat di team proprietaria con canali, huddle, canvas e un assistente AI, solo in cloud.',
    Huly: 'Piattaforma open source tutto in uno (chat, progetti, CRM, HR); il repository principale ora è congelato.',
    AFFiNE: 'Documenti, lavagna e database local-first, con AI e self-hosting opzionali.',
    AppFlowy: 'Alternativa open source a Notion con AI; il self-hosting del backend ora è una distribuzione commerciale.',
    Anytype: 'Appunti local-first con cifratura end-to-end, oggetti, relazioni e chat.',
    Outline: 'Knowledge base di team veloce, source-available, self-hostable.',
    Docmost: 'Wiki collaborativa open source, con un’edizione enterprise per AI, MCP e database.',
    Mattermost: 'Chat di team self-hosted per le aziende, open-core.',
  },
  summaries: {
    Notion:
      'Notion è più rifinito, ha molte più integrazioni e modelli e un ecosistema più grande. Syna si distingue perché è self-hosted, AGPL-3.0, include la chat di team e ti lascia usare il tuo modello AI, anche locale, senza crediti.',
    Slack:
      'La chat, la ricerca e l’ecosistema di integrazioni di Slack sono molto più maturi di quelli di Syna. Syna si distingue perché affianca alla chat una wiki e dei database, in un unico spazio AGPL self-hosted che controlli tu.',
    Huly:
      'Huly mette insieme issue tracking, CRM e HR con la chat, cosa che Syna non fa. Il repository principale è congelato. Syna è sviluppato attivamente, è AGPL-3.0 e aggiunge database, MCP e AI con fonti citate.',
    AFFiNE:
      'AFFiNE è più forte sulla tela local-first che unisce documenti e lavagna. Syna si distingue per la chat di team, la memoria alimentata dai connettori, le risposte AI con fonti che rispettano i permessi e l’assenza di limiti di posti.',
    AppFlowy:
      'AppFlowy ha app native per desktop e mobile e un buon supporto all’AI locale con Ollama. Syna si distingue per un server interamente aperto, senza limiti di posti né licenze a pagamento, più la chat di team, un server MCP incluso gratis e risposte con fonti che rispettano i permessi.',
    Anytype:
      'Anytype è avanti sulla privacy by design: local-first con cifratura end-to-end. Syna è uno spazio di team su server, con ricerca condivisa, connettori, AI e controllo dei permessi, non un archivio personale cifrato.',
    Outline:
      'Outline è una wiki più focalizzata e molto veloce. Syna si distingue perché è AGPL-3.0, gratis senza piani a pagamento, e aggiunge database, chat, connettori, AI a scelta e livelli di riservatezza.',
    Docmost:
      'Docmost è una wiki pulita e collaudata, semplice da installare. Syna si distingue perché include AI, MCP, database e permessi sulle pagine nella versione AGPL gratuita, non dietro una licenza a pagamento.',
    Mattermost:
      'Mattermost è la piattaforma di chat più affermata e solida per le aziende, con opzioni di compliance e alta disponibilità. Syna si distingue perché è un solo spazio con wiki, database, AI e connettori, senza limiti sulla cronologia dei messaggi.',
  },
};

export const compare: Record<Locale, CompareCopy> = { en, it };
