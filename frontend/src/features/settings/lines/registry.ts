import type { Duty, Project, Workspace } from '@/api/hooks'
import { isAdminRole } from '@/api/hooks'
import { inApp } from '@/lib/server'
import type { AdminSection, SettingsSection, YouSection } from '@/lib/paths'

/*
 * Every setting is a line of one page. This is the only list of them: the pages, the search,
 * "Advanced" and "N more settings" all read it. The name of a line is `lines.<id>` in the
 * translations. Pure, so the rules are tested without rendering anything.
 */

export type YouPage = YouSection
export type WorkspacePage = SettingsSection
export type ServerPage = AdminSection
export type PageId =
  `you.${YouPage}` | `ws.${WorkspacePage}` | `server.${ServerPage}` | 'project.project'

export type LineAccess = 'edit' | 'read' | 'hidden'

interface LineShape {
  id: string
  page: string
  /** Under "Advanced", the last line of the page. */
  advanced?: true
  /** Stands for a list of things (people, invites, sources): the search leads to its page. */
  list?: true
  /** What somebody who manages nothing may do with it. Hidden when not given. */
  member?: 'read' | 'edit'
  /** Not in a personal workspace. */
  company?: true
  /** For the owners of the workspace only. */
  owner?: true
  /** The part of the administration it belongs to: who looks after it changes the line too. */
  duty?: Duty
  /** Where there is nobody else: with other people, a page of its own says who may. */
  personal?: true
  /** Of the phone in the hand: only inside the app. */
  app?: true
  /** Words that find it, in Italian and English. Matched, never shown. */
  keywords: string
}

export const LINES = [
  { id: 'you.photo', page: 'profile', keywords: 'immagine avatar faccia ritratto picture avatar' },
  { id: 'you.name', page: 'profile', keywords: 'come mi chiamo cognome' },
  { id: 'you.address', page: 'profile', keywords: 'indirizzo posta account mail' },
  {
    id: 'you.meetingLink',
    page: 'profile',
    keywords: 'chiamata video zoom meet teams stanza personale chiamate zoom meet teams call',
  },
  {
    id: 'you.theme',
    page: 'profile',
    keywords: 'scuro chiaro notte nero dark bianco colori aspetto dark light night appearance',
  },
  {
    id: 'you.textSize',
    page: 'profile',
    keywords: 'grande piccolo caratteri lettere zoom ingrandire font zoom bigger',
  },
  { id: 'you.language', page: 'profile', keywords: 'italiano inglese english italian english' },
  { id: 'you.memories', page: 'profile', keywords: 'memory remember about me' },
  {
    id: 'you.whoKnows',
    page: 'profile',
    keywords: 'chiedetemi di non propormi esperto colleghi suggerire ask me about expert suggest',
  },
  {
    id: 'you.google',
    page: 'profile',
    advanced: true,
    keywords: 'collega calendario gmail connect calendar gmail',
  },
  {
    id: 'you.transparency',
    page: 'profile',
    advanced: true,
    keywords: 'vetro effetti pannelli accessibilità glass blur effects accessibility',
  },
  {
    id: 'you.firstSteps',
    page: 'profile',
    advanced: true,
    keywords: 'tutorial introduzione inizio aiuto tutorial onboarding checklist',
  },
  { id: 'you.colours', page: 'profile', advanced: true, keywords: 'palette font palette font' },
  { id: 'you.bell', page: 'notifications', keywords: 'notifiche app avvisi notifications' },
  {
    id: 'you.push',
    page: 'notifications',
    keywords:
      'push notifiche browser telefono iphone avviso dispositivo prova avvisi phone device notifications',
  },
  {
    id: 'you.emailDelay',
    page: 'notifications',
    keywords: 'email mail posta avvisi notifiche spegni meno mail notifications',
  },
  {
    id: 'you.quiet',
    page: 'notifications',
    keywords: 'silenzio notte orari sera ore dormire weekend avvisi quiet hours night silence',
  },
  {
    id: 'you.pause',
    page: 'notifications',
    keywords: 'ferma sospendi ferie vacanza silenzia tutto avvisi mute stop notifications',
  },
  {
    id: 'you.conversations',
    page: 'notifications',
    keywords:
      'canali chat messaggi silenzia silenziare muto una per una menzioni avvisi meno channels mute messages',
  },
  {
    id: 'you.keywords',
    page: 'notifications',
    keywords:
      'parole chiave termini nome cliente avvisami quando si parla di keywords alerts highlight words',
  },
  {
    id: 'you.briefing',
    page: 'notifications',
    keywords: 'briefing mattina riepilogo quotidiano progetti seguiti briefing digest morning',
  },
  {
    id: 'you.notificationText',
    page: 'notifications',
    advanced: true,
    keywords: 'testo messaggio anteprima privacy email push contenuto preview privacy message text',
  },
  { id: 'you.timeZone', page: 'notifications', advanced: true, keywords: 'ora orario clock hour' },
  {
    id: 'you.calendar',
    page: 'notifications',
    advanced: true,
    keywords: 'calendario link ics attività scadenza google outlook ics due dates google outlook',
  },
  { id: 'you.password', page: 'security', keywords: 'cambiare accesso credenziali login' },
  {
    id: 'you.twoStep',
    page: 'security',
    keywords:
      'due passaggi 2fa otp autenticazione verifica authenticator recupero riserva codici two-step 2fa authenticator recovery',
  },
  { id: 'you.passkeys', page: 'security', keywords: 'passkey touch id face id' },
  {
    id: 'you.sessions',
    page: 'security',
    list: true,
    keywords: 'app telefono iphone android sessions devices phone sign out logout',
  },
  {
    id: 'you.appLock',
    page: 'security',
    app: true,
    keywords:
      'blocco face id touch id impronta codice telefono app lock fingerprint passcode phone',
  },
  {
    id: 'you.waiting',
    page: 'security',
    app: true,
    keywords: 'condiviso condividi in attesa partire telefono shared share waiting phone',
  },
  {
    id: 'you.blocked',
    page: 'security',
    keywords: 'bloccate bloccare bloccati persone molestie sbloccare block unblock people',
  },
  {
    id: 'you.deleteAccount',
    page: 'security',
    keywords:
      'eliminare cancellare chiudere rimuovere account profilo dati delete remove close account erase data',
  },
  {
    id: 'you.connect',
    page: 'tokens',
    keywords:
      'claude chatgpt cursor mcp connettore connetti agente collegare oauth server url ai agent mcp claude chatgpt cursor',
  },
  { id: 'you.apps', page: 'tokens', list: true, keywords: 'agents tokens access revoke' },
  {
    id: 'you.agentLog',
    page: 'tokens',
    keywords: 'attività agenti modifiche storico scritture history writes activity',
  },
  {
    id: 'you.bookmarklet',
    page: 'tokens',
    keywords:
      'cattura bookmarklet preferiti pulsante salvare pagina web segnalibro capture save clip',
  },
  {
    id: 'you.forward',
    page: 'tokens',
    keywords: 'cattura email inoltra indirizzo salvare mail capture mail address',
  },
  {
    id: 'you.newKey',
    page: 'tokens',
    advanced: true,
    keywords: 'token api accesso personale programma script token api script',
  },
  {
    id: 'you.captureKeys',
    page: 'tokens',
    advanced: true,
    keywords: 'token capture shortcut iphone',
  },
  {
    id: 'you.disconnected',
    page: 'tokens',
    advanced: true,
    keywords: 'token revocati vecchi revoked tokens',
  },
  {
    id: 'you.skill',
    page: 'tokens',
    advanced: true,
    keywords: 'scarica file skill istruzioni download skill',
  },
  {
    id: 'you.serverGuide',
    page: 'tokens',
    advanced: true,
    keywords: 'agenti guida istruzioni server agent guide',
  },
  {
    id: 'ws.name',
    page: 'general',
    member: 'read',
    keywords: 'rinomina spazio azienda rename workspace',
  },
  { id: 'ws.icon', page: 'general', member: 'read', keywords: 'emoji logo simbolo emoji logo' },
  {
    id: 'ws.timeZone',
    page: 'general',
    member: 'read',
    keywords: 'ora orario roma clock schedule',
  },
  {
    id: 'ws.snippets',
    page: 'general',
    member: 'edit',
    keywords: 'testi pronti modelli frasi risposte rapide snippet snippets canned replies text',
  },
  {
    id: 'ws.width',
    page: 'general',
    member: 'read',
    keywords: 'pagina larga stretta colonne wide narrow page',
  },
  {
    id: 'ws.subpages',
    page: 'general',
    member: 'read',
    keywords: 'pagine contenute elenco child pages',
  },
  {
    id: 'ws.backlinks',
    page: 'general',
    member: 'read',
    keywords: 'collegamenti backlink link chi parla di questa pagina backlinks',
  },
  {
    id: 'ws.rowFields',
    page: 'general',
    advanced: true,
    member: 'read',
    keywords: 'proprietà database tabella pannello scheda database properties panel',
  },
  {
    id: 'ws.different',
    page: 'general',
    advanced: true,
    member: 'read',
    keywords: 'eccezioni progetti pagine overrides exceptions',
  },
  { id: 'ws.templates', page: 'general', advanced: true, keywords: 'project template' },
  {
    id: 'ws.delete',
    page: 'general',
    advanced: true,
    company: true,
    owner: true,
    keywords: 'cancella chiudi rimuovi remove close trash',
  },
  {
    id: 'ws.invite',
    page: 'people',
    company: true,
    duty: 'people',
    keywords: 'invitare aggiungere collega nuovo membro utente persona add people members email',
  },
  {
    id: 'ws.people',
    page: 'people',
    list: true,
    member: 'read',
    company: true,
    duty: 'people',
    keywords:
      'membri ruoli ruolo permessi chi vede cosa accesso accessi sospendi rimuovi utenti colleghi amministratore livello può vedere progetti quali solo alcuni limitare people members roles access',
  },
  {
    id: 'ws.teams',
    page: 'people',
    list: true,
    member: 'read',
    company: true,
    duty: 'people',
    keywords: 'gruppo reparto team squadra progetti insieme permessi accesso group department',
  },
  {
    id: 'ws.invites',
    page: 'people',
    list: true,
    company: true,
    duty: 'people',
    keywords: 'pending invitations',
  },
  {
    id: 'ws.guests',
    page: 'people',
    company: true,
    duty: 'people',
    keywords: 'esterni clienti fornitori ospite guest fuori azienda external clients',
  },
  {
    id: 'ws.grid',
    page: 'people',
    advanced: true,
    company: true,
    duty: 'people',
    keywords: 'tabella griglia tutti insieme accessi permessi access permissions table',
  },
  {
    id: 'ws.accessReview',
    page: 'people',
    advanced: true,
    company: true,
    owner: true,
    keywords:
      'revisione periodica controllo accessi permessi chi ha ancora iso soc audit periodic review access check',
  },
  {
    id: 'ws.levels',
    page: 'people',
    advanced: true,
    member: 'read',
    company: true,
    keywords:
      'pubblico interno riservato confidenziale clearance segreto clearance public internal secret',
  },
  {
    id: 'ws.requireTwoStep',
    page: 'people',
    advanced: true,
    member: 'read',
    company: true,
    duty: 'security',
    keywords: 'due passaggi 2fa obbligatoria sicurezza verifica two-step 2fa mandatory',
  },
  {
    id: 'ws.mayProjects',
    page: 'allowed',
    member: 'read',
    company: true,
    keywords: 'nuovo progetto creare chi può permesso new project create who can permission',
  },
  {
    id: 'ws.mayPublish',
    page: 'allowed',
    member: 'read',
    company: true,
    keywords:
      'condividere pubblico link web sito modulo internet pubblicare chi può public link share web site form',
  },
  {
    id: 'ws.mayExport',
    page: 'allowed',
    member: 'read',
    company: true,
    keywords: 'scaricare esporta csv copia dati backup chi può export download data',
  },
  {
    id: 'ws.mayGuests',
    page: 'allowed',
    member: 'read',
    company: true,
    keywords: 'esterni clienti fornitori ospite invitare chi può guests external invite',
  },
  {
    id: 'ws.maySources',
    page: 'allowed',
    member: 'read',
    company: true,
    keywords: 'posta drive calendario connettore collegare chi può mail source connector connect',
  },
  {
    id: 'ws.mayApps',
    page: 'allowed',
    member: 'read',
    company: true,
    keywords:
      'claude chatgpt cursor mcp chiave token assistente collegare chi può assistant app key connect',
  },
  {
    id: 'ws.mayAgents',
    page: 'allowed',
    member: 'read',
    company: true,
    keywords: 'agente automatico creare chi può agent create automatic',
  },
  {
    id: 'ws.aiLimit',
    page: 'models',
    member: 'read',
    duty: 'security',
    keywords:
      'limite esterna modello privacy dati riservati fuori escono openai anthropic riservatezza confidenziale ceiling privacy external processing',
  },
  {
    id: 'ws.directMessages',
    page: 'models',
    member: 'read',
    company: true,
    keywords: 'memoria conversazioni private impara ricorda chat memory conversations',
  },
  {
    id: 'ws.whoKnows',
    page: 'models',
    member: 'read',
    company: true,
    keywords: 'esperto a chi chiedere persone colleghi competenze expert who to ask people',
  },
  {
    id: 'ws.cost',
    page: 'models',
    duty: 'ai',
    keywords: 'consumi spesa prezzo token dollari uso richieste costo usage tokens spend',
  },
  {
    id: 'ws.modelAnswers',
    page: 'models',
    advanced: true,
    member: 'read',
    duty: 'ai',
    keywords: 'chat claude gpt fornitore chiave api intelligenza llm provider api key',
  },
  {
    id: 'ws.modelJobs',
    page: 'models',
    advanced: true,
    member: 'read',
    duty: 'ai',
    keywords: 'riassunti veloce fornitore chiave api llm provider api key summary',
  },
  {
    id: 'ws.modelSearch',
    page: 'models',
    advanced: true,
    member: 'read',
    duty: 'ai',
    keywords: 'embedding significato fornitore chiave api embedding provider api key',
  },
  {
    id: 'ws.searchIndex',
    page: 'models',
    advanced: true,
    keywords: 'ricostruisci cerca significato rebuild reindex',
  },
  {
    id: 'ws.agents',
    page: 'agents',
    member: 'read',
    company: true,
    list: true,
    keywords:
      'agente automatico assistente riepilogo promemoria pianifica bot agent assistant automatic summary reminder schedule',
  },
  {
    id: 'ws.agentsLimit',
    page: 'agents',
    company: true,
    keywords: 'spesa costo budget limite mese persona agente cost spend cap month person agent',
  },
  {
    id: 'ws.calls',
    page: 'calls',
    member: 'read',
    company: true,
    keywords: 'chiamate video audio jitsi zoom meet riunione telefono video meet jitsi',
  },
  {
    id: 'ws.linkPreviews',
    page: 'calls',
    company: true,
    keywords: 'link immagine titolo sito unfurl card',
  },
  { id: 'ws.emoji', page: 'calls', member: 'edit', company: true, keywords: 'reactions custom' },
  {
    id: 'ws.emojiWho',
    page: 'calls',
    member: 'read',
    company: true,
    keywords: 'faccine permesso reactions permission',
  },
  {
    id: 'ws.groups',
    page: 'calls',
    member: 'read',
    company: true,
    keywords: 'team squadra chiocciola menzione reparto mention team',
  },
  {
    id: 'ws.outsideText',
    page: 'calls',
    member: 'read',
    company: true,
    keywords:
      'notifiche testo messaggio privacy email push contenuto notifications privacy preview',
  },
  {
    id: 'ws.outsideDefault',
    page: 'calls',
    company: true,
    keywords: 'notifiche testo predefinito notifications preview default',
  },
  {
    id: 'ws.callRooms',
    page: 'calls',
    advanced: true,
    company: true,
    keywords: 'jitsi server chiamate url modello jitsi url template',
  },
  {
    id: 'ws.callHosts',
    page: 'calls',
    advanced: true,
    company: true,
    keywords: 'zoom meet teams chiamate host zoom meet allowlist',
  },
  {
    id: 'ws.callLog',
    page: 'calls',
    advanced: true,
    company: true,
    keywords: 'registro database tabella riunioni database meetings',
  },
  {
    id: 'ws.retention',
    page: 'calls',
    company: true,
    keywords:
      'conservazione durata eliminare cancellare vecchi messaggi scadenza retention expire delete old messages',
  },
  {
    id: 'ws.legalHold',
    page: 'calls',
    company: true,
    keywords: 'blocco legale conservazione contenzioso eliminare legal hold litigation delete',
  },
  {
    id: 'ws.slack',
    page: 'calls',
    company: true,
    keywords:
      'importa storia canali messaggi archivio esportazione history channels archive export',
  },
  {
    id: 'ws.atlassian',
    page: 'calls',
    company: true,
    keywords:
      'confluence jira atlassian data center server importa migra pagine issue backup import migrate pages issues',
  },
  {
    id: 'ws.bots',
    page: 'calls',
    advanced: true,
    company: true,
    keywords: 'robot automazione messaggi token webhook webhook integration token',
  },
  {
    id: 'ws.botPreviews',
    page: 'calls',
    advanced: true,
    company: true,
    keywords: 'link webhook webhook unfurl',
  },
  {
    id: 'ws.publish',
    page: 'sharing',
    personal: true,
    keywords:
      'condividere pubblico link web sito internet pubblicare condivisione public link share web',
  },
  {
    id: 'ws.publicPages',
    page: 'sharing',
    list: true,
    duty: 'security',
    keywords: 'public links share web site',
  },
  {
    id: 'ws.export',
    page: 'sharing',
    keywords: 'esporta backup zip scarica copia dati backup download zip data',
  },
  { id: 'ws.trash', page: 'sharing', owner: true, keywords: 'deleted restore' },
  { id: 'ws.publicName', page: 'sharing', advanced: true, keywords: 'pubbliche web public pages' },
  {
    id: 'ws.stale',
    page: 'sharing',
    advanced: true,
    keywords: 'rivedere scadenza giorni aggiornare salute review days outdated',
  },
  {
    id: 'you.addServer',
    page: 'servers',
    keywords: 'collega altro server istanza community federazione link another instance connect',
  },
  {
    id: 'you.servers',
    page: 'servers',
    list: true,
    keywords: 'altri server collegati istanze rimuovi scollega linked instances unlink remove',
  },
  {
    id: 'server.accounts',
    page: 'users',
    list: true,
    keywords:
      'utenti persone blocca disattiva amministratore server telefono perso users block reset',
  },
  {
    id: 'server.sso',
    page: 'users',
    keywords:
      'sso accesso unico google workspace microsoft okta oidc login single sign-on oidc okta',
  },
  { id: 'server.ssoWho', page: 'users', keywords: 'dominio email invitati registrazione domains' },
  {
    id: 'server.app',
    page: 'users',
    keywords: 'app iphone ipad android mac telefono dispositivi phone devices mobile',
  },
  {
    id: 'server.appOffline',
    page: 'users',
    keywords: 'app offline senza rete salvato telefono connessione without network saved phone',
  },
  {
    id: 'server.push',
    page: 'users',
    keywords: 'notifiche push avvisi telefono browser vapid relay ponte notifications phone',
  },
  {
    id: 'server.ssoDetails',
    page: 'users',
    advanced: true,
    keywords: 'issuer client id secret scope redirect oidc provider issuer client id secret oidc',
  },
  {
    id: 'server.ask',
    page: 'agents',
    keywords: 'modalità agente strumenti modifiche ask agent mode tools',
  },
  {
    id: 'server.workspaceAgents',
    page: 'agents',
    keywords: 'agenti spazi di lavoro ferma spegni tutti workspace agents stop all off',
  },
  {
    id: 'server.guide',
    page: 'agents',
    keywords: 'agenti guida regole prompt cosa leggono mcp agent guide',
  },
  {
    id: 'server.reports',
    page: 'agents',
    keywords: 'agenti feedback errori strumenti mancanti problemi feedback bugs',
  },
  {
    id: 'server.mcp',
    page: 'agents',
    advanced: true,
    keywords: 'agenti mcp server claude chatgpt accendi spegni mcp off',
  },
  {
    id: 'server.palette',
    page: 'appearance',
    keywords: 'palette tema tinta verde blu colours theme',
  },
  { id: 'server.font', page: 'appearance', keywords: 'font scrittura lettere typeface' },
  {
    id: 'server.rowFields',
    page: 'appearance',
    advanced: true,
    keywords: 'proprietà database tabella pannello database properties panel',
  },
  {
    id: 'server.sources',
    page: 'sources',
    list: true,
    keywords:
      'google drive gmail importa collega regole calendario origine connections drive gmail rules',
  },
  {
    id: 'server.unsorted',
    page: 'sources',
    keywords: 'elementi senza progetto regole routing inbox',
  },
  { id: 'server.deletedWorkspaces', page: 'sources', keywords: 'trash restore' },
  {
    id: 'server.linking',
    page: 'links',
    keywords:
      'altri server istanze collegare federazione indirizzi link instances federation hosts',
  },
  {
    id: 'server.acceptLinks',
    page: 'links',
    keywords:
      'accettare altri server istanze ingresso collegamenti accept links instances incoming',
  },
  { id: 'server.failedJobs', page: 'status', keywords: 'errors retry' },
  { id: 'server.worker', page: 'status', keywords: 'worker processi motore health' },
  { id: 'server.queue', page: 'status', keywords: 'coda lavori pending' },
  {
    id: 'server.database',
    page: 'status',
    keywords: 'database postgres versione migration postgres',
  },
  {
    id: 'server.disk',
    page: 'status',
    keywords: 'archiviazione file memoria gigabyte pieno storage',
  },
  {
    id: 'server.cost',
    page: 'status',
    keywords: 'consumi spesa prezzo token dollari spazi costo usage tokens',
  },
  {
    id: 'server.log',
    page: 'status',
    advanced: true,
    keywords: 'attività log accessi storico audit activity',
  },
  { id: 'project.name', page: 'project', member: 'read', keywords: 'rinomina rename' },
  { id: 'project.icon', page: 'project', member: 'read', keywords: 'emoji emoji' },
  {
    id: 'project.visibility',
    page: 'project',
    member: 'read',
    company: true,
    keywords: 'privato aperto accesso visibile chiuso private open access',
  },
  {
    id: 'project.people',
    page: 'project',
    member: 'read',
    company: true,
    keywords: 'members roles',
  },
  {
    id: 'project.startLevel',
    page: 'project',
    member: 'read',
    keywords: 'riservatezza livello predefinito confidentiality',
  },
  {
    id: 'project.facts',
    page: 'project',
    advanced: true,
    member: 'read',
    keywords: 'fatti estratti revisione memoria memory facts review',
  },
  {
    id: 'project.guide',
    page: 'project',
    advanced: true,
    keywords: 'agenti guida regole agent guide mcp',
  },
  { id: 'project.default', page: 'project', advanced: true, keywords: 'predefinito general' },
  {
    id: 'project.verifyEvery',
    page: 'project',
    advanced: true,
    keywords: 'verifica scadenza giorni verification review',
  },
  {
    id: 'project.verifyReset',
    page: 'project',
    advanced: true,
    keywords: 'azzera verifica verification',
  },
  {
    id: 'project.width',
    page: 'project',
    advanced: true,
    keywords: 'larga stretta schermo wide narrow full width',
  },
  { id: 'project.subpages', page: 'project', advanced: true, keywords: 'sottopagine children' },
  {
    id: 'project.backlinks',
    page: 'project',
    advanced: true,
    keywords: 'collegamenti backlink links',
  },
  {
    id: 'project.rowFields',
    page: 'project',
    advanced: true,
    keywords: 'proprietà database righe properties rows layout',
  },
  {
    id: 'project.template',
    page: 'project',
    advanced: true,
    keywords: 'template copia template copy',
  },
  {
    id: 'project.export',
    page: 'project',
    advanced: true,
    keywords: 'zip backup copia scarica backup zip download',
  },
  {
    id: 'project.move',
    page: 'project',
    advanced: true,
    owner: true,
    keywords: 'unisci altro spazio progetto transfer merge workspace',
  },
  { id: 'project.archive', page: 'project', advanced: true, keywords: 'chiudi finito hide close' },
  {
    id: 'project.delete',
    page: 'project',
    advanced: true,
    owner: true,
    keywords: 'cancella cestino remove trash',
  },
] as const satisfies readonly LineShape[]

export type LineId = (typeof LINES)[number]['id']

export interface LineDef extends LineShape {
  id: LineId
  pageId: PageId
}

export const LINE_LIST: LineDef[] = LINES.map((line) => ({
  ...line,
  pageId: `${line.id.split('.')[0]}.${line.page}` as PageId,
}))

const BY_ID = new Map(LINE_LIST.map((line) => [line.id, line]))

export function lineDef(id: LineId): LineDef {
  return BY_ID.get(id)!
}

export function isLineId(id: string): id is LineId {
  return BY_ID.has(id as LineId)
}

/** Who is looking: what they are in the workspace and the project on screen, and the server. */
export interface Viewer {
  workspace: Pick<Workspace, 'kind' | 'role'> & Partial<Pick<Workspace, 'duties'>>
  project?: Pick<Project, 'role'>
  instanceAdmin: boolean
}

/** What this person may do with a line. */
export function lineAccess(line: LineDef, viewer: Viewer): LineAccess {
  const [scope] = line.id.split('.')
  if (scope === 'you') return line.app && !inApp ? 'hidden' : 'edit'
  if (scope === 'server') return viewer.instanceAdmin ? 'edit' : 'hidden'
  const { workspace } = viewer
  if (workspace.role === 'guest') return 'hidden'
  if (line.owner && workspace.role !== 'owner') return 'hidden'
  if (workspace.kind === 'personal') return line.company ? 'hidden' : 'edit'
  if (line.personal) return 'hidden'
  if (line.owner) return 'edit'
  if (line.duty && workspace.duties?.includes(line.duty)) return 'edit'
  const manager = isAdminRole(workspace.role)
  if (scope === 'project') {
    // These belong to the workspace, whoever manages the project.
    if (line.id === 'project.default' || line.id === 'project.template')
      return manager ? 'edit' : 'hidden'
    if (viewer.project && isAdminRole(viewer.project.role)) return 'edit'
  } else if (manager) return 'edit'
  return line.member ?? 'hidden'
}

/** How many lines of a page are only for the people who manage it, without the owner's own. */
export function hiddenCount(page: PageId, viewer: Viewer): number {
  if (viewer.workspace.kind === 'personal' || viewer.workspace.role === 'guest') return 0
  return LINE_LIST.filter(
    (line) =>
      line.pageId === page &&
      !line.owner &&
      !line.personal &&
      lineAccess(line, viewer) === 'hidden',
  ).length
}

/** Lower case, without accents or typographic apostrophes, for matching. */
export function normalise(text: string): string {
  return text
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[\u2019']/g, ' ')
}

/** The words typed, each without the last letter when long: "notifica" finds "notifiche". */
export function searchWords(query: string): string[] {
  return normalise(query)
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean)
    .map((word) => (word.length > 4 ? word.slice(0, -1) : word))
}

/** Whether every word typed is in the text. */
export function matches(words: string[], text: string): boolean {
  const haystack = normalise(text)
  return words.length > 0 && words.every((word) => haystack.includes(word))
}

/** The lines the person can see that match, by their name, their page and their keywords. */
export function findLines(
  query: string,
  viewer: Viewer,
  names: { line: (id: LineId) => string; page: (page: PageId) => string },
  pages: PageId[],
): LineDef[] {
  const words = searchWords(query)
  return LINE_LIST.filter(
    (line) =>
      pages.includes(line.pageId) &&
      lineAccess(line, viewer) !== 'hidden' &&
      matches(words, `${names.line(line.id)} ${names.page(line.pageId)} ${line.keywords}`),
  )
}

// --- Pages -------------------------------------------------------------------

export const YOU_PAGES: YouPage[] = ['profile', 'notifications', 'security', 'tokens', 'servers']
export const WORKSPACE_PAGES: WorkspacePage[] = [
  'general',
  'people',
  'allowed',
  'models',
  'agents',
  'calls',
  'sharing',
  'activity',
]
export const SERVER_PAGES: ServerPage[] = [
  'users',
  'agents',
  'appearance',
  'sources',
  'links',
  'status',
]

const PERSONAL_PAGES: WorkspacePage[] = ['general', 'models', 'sharing']
/** Pages somebody who manages nothing finds in the index with a lock. */
const CLOSED_TO_MEMBERS: WorkspacePage[] = ['sharing', 'activity']
/** The pages a part of the administration is about. */
const PAGE_DUTY: Partial<Record<PageId, Duty>> = {
  'ws.people': 'people',
  'ws.models': 'ai',
  'ws.sharing': 'security',
  'ws.activity': 'security',
}

const looksAfter = (workspace: Viewer['workspace'], page: PageId) => {
  const duty = PAGE_DUTY[page]
  return isAdminRole(workspace.role) || Boolean(duty && workspace.duties?.includes(duty))
}

/** The pages of a workspace this person has in the index. */
export function workspacePages(workspace: Viewer['workspace']): WorkspacePage[] {
  if (workspace.kind === 'personal') return PERSONAL_PAGES
  if (workspace.role === 'guest') return ['general']
  return WORKSPACE_PAGES
}

/** Whether a page only says who can open it. */
export function pageClosed(workspace: Viewer['workspace'], page: WorkspacePage): boolean {
  if (workspace.kind === 'personal') return false
  if (workspace.role === 'guest') return true
  return CLOSED_TO_MEMBERS.includes(page) && !looksAfter(workspace, `ws.${page}`)
}

/** Whether this person changes the page, or only reads it. */
export function pageEditable(page: PageId, viewer: Viewer): boolean {
  if (page.startsWith('you.')) return true
  if (page.startsWith('server.')) return viewer.instanceAdmin
  if (viewer.workspace.kind === 'personal' || looksAfter(viewer.workspace, page)) return true
  return page === 'project.project' && Boolean(viewer.project && isAdminRole(viewer.project.role))
}
