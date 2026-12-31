"""The words of the analysis and of the parity document, in English and in Italian."""

from collections import Counter
from collections.abc import Iterable
from typing import Any

from syna.atlassian_import.model import Lost

type _Words = tuple[str, str]

# fmt: off
_TEXTS: dict[str, _Words] = {
    "months": (
        "January February March April May June July August September October November December",
        "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre "
        "dicembre"),
    "not_said": ("not said in the backup", "il backup non lo dice"),
    "under_two_minutes": ("under two minutes", "meno di due minuti"),
    "minutes": ("about {count} minutes", "circa {count} minuti"),
    "hours": ("about {count} hours", "circa {count} ore"),
    "same": ("the same", "uguale"),
    "changed": ("in another form", "in altra forma"),
    "missing": ("left out", "escluso"),
    "altered": ("not as the report says", "diverso da come dice il rapporto"),
    "unreported": ("never reported", "mai segnalato"),
    # The analysis.
    "analysis_title": ("What Syna would take over from this {product}",
                       "Cosa Syna prende da questo {product}"),
    "analysis_lead": (
        "{share} of {total} elements come across the same. {changed} come in another form and "
        "{missing} stay out, each with its reason below.",
        "Il {share} di {total} elementi passa uguale. {changed} passano in altra forma e "
        "{missing} restano fuori, ognuno con il motivo qui sotto."),
    "places_confluence": ("spaces", "spazi"),
    "places_jira": ("projects", "progetti"),
    "people_active": ("active accounts", "account attivi"),
    "time_fact": ("to import it", "per importarlo"),
    "disk_fact": ("on the disk of Syna", "sul disco di Syna"),
    "attention": ("What needs a person", "Cosa richiede una persona"),
    "attention_none": ("Nothing: it can go as it is.", "Niente: può partire così com'è."),
    # Each says how many after what: it reads as well for one as for many.
    "attention_restriction_unknown": (
        "Restrictions that do not say which page they are for: {count}. Somebody was kept out of a "
        "page and we cannot tell which, so more people may read it here than there. The import "
        "starts only after an admin accepts this. Look in the source for pages with restrictions, "
        "or make the backup again.",
        "Restrizioni che non dicono per quale pagina sono: {count}. Qualcuno era escluso da una "
        "pagina e non si può dire quale, quindi qui potrebbero leggerla più persone che là. "
        "L'importazione parte solo dopo che un amministratore lo accetta. Vanno cercate nella "
        "fonte le pagine con restrizioni, o va rifatto il backup."),
    "attention_parents_missing": (
        "Pages under a page that is not in the backup: {count}. Who could read them was said "
        "there too, so they open for nobody. Export the whole space, or the whole site.",
        "Pagine sotto una pagina che non è nel backup: {count}. Anche lì era detto chi poteva "
        "leggerle, quindi non si aprono a nessuno. Va esportato l'intero spazio, o l'intero sito."),
    "attention_timezone": (
        "The backup does not say for sure the time zone of the server ({timezone}): every date may "
        "be some hours off. Give it with --timezone, as in --timezone Europe/Rome.",
        "Il backup non dice con certezza il fuso orario del server ({timezone}): ogni data può "
        "essere sbagliata di qualche ora. Si dà con --timezone, per esempio --timezone "
        "Europe/Rome."),
    "attention_nested_groups": (
        "People who are in a group only through another group: {count}. The backup does not say "
        "whether that counted in the source, and Syna does not count it, so that nobody reads "
        "more. If it counted there, pass --nested-groups.",
        "Persone che stanno in un gruppo solo attraverso un altro gruppo: {count}. Il backup non "
        "dice se nella fonte contava e Syna non lo conta, così nessuno legge di più. Se là "
        "contava, va passato --nested-groups."),
    "attention_nobody": (
        "Pages or issues that would open for nobody: {count}. Who could read them has left, or "
        "cannot be told, and they would stay out. To bring them, give them a reader in the source "
        "and make the backup again. By id, the first ones: {ids}.",
        "Pagine o issue che non si aprirebbero a nessuno: {count}. Chi poteva leggerle non c'è "
        "più, o non si riconosce, e resterebbero fuori. Per portarle, va dato loro un lettore "
        "nella fonte e rifatto il backup. Per id, le prime: {ids}."),
    "attention_untold": (
        "Spaces for groups the backup does not say who is in, as the export of one space does: "
        "{count}. They come in only if an admin says that everybody read them. A backup of the "
        "whole site settles it.",
        "Spazi per gruppi di cui il backup non dice i membri, come succede esportando un solo "
        "spazio: {count}. Entrano solo se un amministratore dice che li leggevano tutti. Un backup "
        "dell'intero sito risolve."),
    "attention_status_assumed": (
        "The backup does not say who had left, as the export of one space does not, and names "
        "{count} people. Nobody of them comes in until an admin says that they could all still "
        "log in; this page is reckoned as if they said so.",
        "Il backup non dice chi era già andato via, come l'esportazione di un solo spazio, e "
        "nomina {count} persone. Nessuna entra finché un amministratore non dice che potevano "
        "ancora accedere tutte; questa pagina è calcolata come se l'avesse detto."),
    "attention_without_access": (
        "Active accounts that could not log in, in no group with access to an application of "
        "Jira: {count}. They read nothing there and read nothing in Syna, whatever names them. An "
        "application whose licence has ended keeps its groups in the backup, so its people count "
        "as able to log in: take out of those groups who should not come.",
        "Account attivi che non potevano accedere, perché in nessun gruppo con accesso a "
        "un'applicazione di Jira: {count}. Là non leggono nulla e non leggono nulla in Syna, "
        "chiunque li nomini. Un'applicazione con la licenza scaduta tiene i suoi gruppi nel "
        "backup, quindi le sue persone contano come chi può accedere: va tolto da quei gruppi chi "
        "non deve arrivare."),
    "attention_no_address": (
        "Active accounts without an e-mail address in the backup: {count}. Syna knows a person by "
        "their address, so they read nothing that was restricted until somebody lets them in.",
        "Account attivi senza un indirizzo e-mail nel backup: {count}. Syna riconosce una persona "
        "dall'indirizzo, quindi non leggono nulla di riservato finché qualcuno non li fa entrare."),
    "attention_same_address": (
        "Active accounts that share their address with another one: {count}. An address says who "
        "somebody is only when it is theirs alone: they count as people without one.",
        "Account attivi che condividono l'indirizzo con un altro: {count}. Un indirizzo dice chi è "
        "una persona solo se è soltanto suo: contano come persone senza indirizzo."),
    "attention_groups_unknown": (
        "Groups named in the permissions, with nobody said to be in them: {count}. What is for "
        "them alone opens for nobody. A backup of the whole site says who is in them.",
        "Gruppi citati nei permessi senza dire chi ne fa parte: {count}. Ciò che è solo per loro "
        "non si apre a nessuno. Un backup dell'intero sito dice chi ne fa parte."),
    "attention_macros_missing": (
        "Macros with no equal in Syna: {count} ({names}). A note with their name stays in the "
        "page: look at the pages that need them.",
        "Macro senza equivalente in Syna: {count} ({names}). Nella pagina resta una nota con il "
        "loro nome: vanno guardate le pagine che ne hanno bisogno."),
    "attention_links_missing": (
        "Links to pages the backup does not have: {count}. Their words stay, and lead nowhere.",
        "Link a pagine che il backup non ha: {count}. Le parole restano, e non portano da nessuna "
        "parte."),
    "attention_filters_private": (
        "Saved filters that fewer people could see than read the project: {count}. They are left "
        "out: whoever needs one makes it again.",
        "Filtri salvati che vedevano meno persone di quante leggono il progetto: {count}. Non "
        "passano: chi ne ha bisogno lo rifà."),
    "attention_watchers": (
        "Projects where not everybody could see who watches an issue: {count}. The watchers do "
        "not come: people choose again what to follow.",
        "Progetti in cui non tutti potevano vedere chi osserva una segnalazione: {count}. Gli "
        "osservatori non passano: ognuno sceglie di nuovo cosa seguire."),
    "attention_files_absent": (
        "Files the backup names and does not have: {count}. If they are in a folder of the "
        "server, give it with --attachments.",
        "File che il backup cita e non ha: {count}. Se stanno in una cartella del server, va "
        "indicata con --attachments."),
    "attention_rules_missing": (
        "Conditions, validators and functions of the workflows that are not carried: {count}. "
        "Decide whether the work needs them.",
        "Condizioni, validatori e funzioni dei flussi di lavoro che non passano: {count}. Va "
        "deciso se servono."),
    "attention_automation_again": (
        "Automation rules whose every part has its equal in the automations of Syna: {count}. The "
        "import does not make them: somebody makes them again, by their names in the report.",
        "Regole di automazione di cui ogni parte ha un equivalente nelle automazioni di Syna: "
        "{count}. L'importazione non le crea: vanno rifatte, cercandole per nome nel rapporto."),
    "attention_automation_by_hand": (
        "Automation rules with a part Syna does not have: {count}. Decide what does their work.",
        "Regole di automazione con una parte che Syna non ha: {count}. Va deciso che cosa ne "
        "prende il posto."),
    "attention_automation_unread": (
        "The backup has data of Automation for Jira that this version does not read: there may be "
        "rules we do not list.",
        "Il backup ha dati di Automation for Jira che questa versione non legge: possono esserci "
        "regole che non elenchiamo."),
    "attention_scripts": (
        "Scripts of ScriptRunner: {count}. They are programs of yours and nothing translates a "
        "program: somebody has to decide what each one is for.",
        "Script di ScriptRunner: {count}. Sono programmi vostri e nessuno strumento traduce un "
        "programma: qualcuno deve decidere a cosa serve ognuno."),
    "elements": ("Element by element", "Elemento per elemento"),
    "element": ("Element", "Elemento"),
    "in_backup": ("In the backup", "Nel backup"),
    "reasons": ("What changes, and why", "Cosa cambia, e perché"),
    "what_happens": ("What happens", "Cosa succede"),
    "how_many": ("How many", "Quanti"),
    "left_out": ("In the backup and not carried", "Nel backup e non portato"),
    "left_out_note": (
        "Not pages, issues or files of the count above: what the product keeps beside them.",
        "Non sono pagine, issue o file del conteggio qui sopra: è ciò che il prodotto tiene "
        "accanto."),
    "of_the_product": (
        "Settings and data the product keeps for its own work, of {count} kinds",
        "Impostazioni e dati che il prodotto tiene per sé, di {count} tipi"),
    "readers": ("Who reads what", "Chi legge cosa"),
    "readers_rule": (
        "Nobody reads in Syna what they could not read there, not even who runs the import, unless "
        "an admin opens a space to everybody. When Syna cannot say exactly the same, fewer people "
        "read. An admin of the workspace sees the name of every space that comes, not what is "
        "in it: a space whose very name is a secret can be left out.",
        "Nessuno legge in Syna ciò che là non poteva leggere, neanche chi fa l'importazione, a "
        "meno che un amministratore non apra uno spazio a tutti. Quando Syna non può dire "
        "esattamente la stessa cosa, leggono meno persone. Un amministratore dello spazio di "
        "lavoro vede il nome di ogni spazio che arriva, non ciò che contiene: uno spazio il cui "
        "solo nome è un segreto si può lasciare fuori."),
    "readers_none": ("Nobody who has an account in Syna reads less than today.",
                     "Nessuno, tra chi ha un account in Syna, legge meno di oggi."),
    "readers_everybody": (
        "Spaces or projects everybody with an account reads there: {count}. Here the same people "
        "read them. Who has an account only in Syna does not, unless an admin opens them.",
        "Spazi o progetti che là legge chiunque abbia un account: {count}. Qui li leggono le "
        "stesse persone. Chi ha un account solo in Syna no, a meno che un amministratore non li "
        "apra."),
    "readers_restricted": ("{count} elements are kept for some people only, and stay so.",
                           "{count} elementi sono riservati ad alcune persone, e restano tali."),
    "why_fewer": ("Who will read less, and why", "Chi leggerà meno, e perché"),
    "people": ("People", "Persone"),
    "how_many_items": ("Elements", "Elementi"),
    "macros": ("Macros", "Macro"),
    "macros_note": (
        "In another form: its content is there as text, a picture, a copy or a link. Left out: a "
        "note in the page says its name.",
        "In altra forma: il contenuto c'è, come testo, immagine, copia o link. Escluso: una nota "
        "nella pagina ne dice il nome."),
    "macro": ("Macro", "Macro"),
    "app": ("App", "App"),
    "unknown": ("not known", "non conosciuta"),
    "fields": ("Fields", "Campi"),
    "field": ("Field", "Campo"),
    "type": ("Type in Jira", "Tipo in Jira"),
    "becomes": ("In Syna", "In Syna"),
    "rules": ("Workflow rules", "Regole dei flussi di lavoro"),
    "rule": ("Rule", "Regola"),
    "automation": ("Automations and scripts", "Automazioni e script"),
    "automation_rules": (
        "Rules of Automation for Jira: {count}. Every part of {ready} of them has its equal in "
        "Syna. The import creates none.",
        "Regole di Automation for Jira: {count}. Per {ready} ogni parte ha un equivalente in "
        "Syna. L'importazione non ne crea nessuna."),
    "automation_scripts": (
        "Scripts of ScriptRunner: {count}. They are not translated.",
        "Script di ScriptRunner: {count}. Non vengono tradotti."),
    "into_row_created": ("When a row is created", "Quando si crea una riga"),
    "into_property_changed": ("When a property changes", "Quando cambia una proprietà"),
    "into_schedule": ("At set times", "A orari fissi"),
    "into_button_clicked": ("A button of the row", "Un pulsante della riga"),
    "into_filter": ("The filter of the rule", "Il filtro della regola"),
    "into_set_properties": ("Set properties", "Imposta proprietà"),
    "into_create_row": ("Create a row", "Crea una riga"),
    "into_duplicate_row": ("Duplicate the row", "Duplica la riga"),
    "into_notify": ("A notification, not an e-mail", "Una notifica, non un'e-mail"),
    "into_webhook": ("Webhook", "Webhook"),
    "into_title": ("Title", "Titolo"),
    "into_text": ("Text", "Testo"),
    "into_number": ("Number", "Numero"),
    "into_select": ("One of a list", "Una voce di un elenco"),
    "into_multi_select": ("Several of a list", "Più voci di un elenco"),
    "into_status": ("Status", "Stato"),
    "into_date": ("Date", "Data"),
    "into_checkbox": ("Checkbox", "Casella"),
    "into_url": ("Web address", "Indirizzo web"),
    "into_person": ("People", "Persone"),
    "into_files": ("Files", "File"),
    "into_relation": ("Relation", "Relazione"),
    "into_unique_id": ("Key", "Chiave"),
    "into_mention": ("Mention", "Menzione"),
    "on": ("On", "Attiva"),
    "off": ("Off", "Spenta"),
    "by_hand": ("To make again: every part has its equal",
                "Da rifare: ogni parte ha un equivalente"),
    "no_equal": ("Has a part Syna does not have", "Ha una parte che Syna non ha"),
    "script": ("Script", "Script"),
    "where": ("Where", "Dove"),
    "script_workflow": ("In a workflow", "In un flusso di lavoro"),
    "script_settings": ("In the settings of the app", "Nelle impostazioni dell'app"),
    "script_field": ("In a computed field", "In un campo calcolato"),
    "part": ("Part of a rule", "Parte di una regola"),
    "apps": ("Installed apps", "App installate"),
    "apps_note": (
        "What an app keeps outside of pages and issues is its own and is not read.",
        "Ciò che un'app conserva fuori da pagine e issue è suo e non viene letto."),
    "version": ("Version", "Versione"),
    "time": ("Time and disk", "Tempo e disco"),
    "time_text": (
        "The import takes {time}, worked out from the speed measured on {machine}, with invented "
        "pages. A slower server takes longer, and the document that counts everything again may "
        "take two or three times as long after it. People can work in Syna meanwhile.",
        "L'importazione dura {time}, un calcolo dalla velocità misurata su {machine}, con pagine "
        "inventate. Un server più lento impiega di più, e il documento che riconta tutto può "
        "impiegare dopo due o tre volte tanto. Intanto in Syna si può lavorare."),
    "disk_text": (
        "It takes about {total}: {files} of files and about {database} of database. While it "
        "works it needs {work} more.",
        "Occupa circa {total}: {files} di file e circa {database} di database. Mentre lavora ne "
        "servono altri {work}."),
    "cost": ("What it costs", "Quanto costa"),
    "cost_users_said": ("For {count} people, the number you gave.",
                        "Per {count} persone, il numero che avete dato."),
    "cost_users_counted": (
        "For {count} people: the active accounts of the backup. Who has a licence may be fewer: "
        "give the number with --users.",
        "Per {count} persone: gli account attivi del backup. Chi ha una licenza può essere di "
        "meno: il numero si dà con --users."),
    "product": ("Product", "Prodotto"),
    "tier": ("Counted as", "Contato come"),
    "yearly": ("In a year", "In un anno"),
    "up_to_users": ("up to {count} users", "fino a {count} utenti"),
    "unlimited_users": ("any number of users", "utenti senza limite"),
    "your_price": ("the price you gave", "il prezzo che avete dato"),
    "syna_licence": ("no licence to pay, for any number of users",
                     "nessuna licenza da pagare, con qualsiasi numero di utenti"),
    "cost_other": (
        "{product} asks {yearly} more for the same people, if you have it too: it is not in this "
        "backup.",
        "{product} chiede altri {yearly} per le stesse persone, se avete anche quello: non è in "
        "questo backup."),
    "cost_not_counted": (
        "This is not what you would save. Syna needs a server, somebody who looks after it and, "
        "if you want one, a support contract. They are not counted here because we do not know "
        "them: give the figure with --syna-yearly.",
        "Questo non è il risparmio. Syna richiede un server, qualcuno che lo segua e, se lo "
        "volete, un contratto di assistenza. Qui non sono contati perché non li conosciamo: la "
        "cifra si dà con --syna-yearly."),
    "cost_with_yours": (
        "You put what Syna would cost you at {yours} a year. The difference is {difference}.",
        "Avete stimato in {yours} l'anno il costo di Syna per voi. La differenza è {difference}."),
    "cost_source": (
        "Public list prices of Atlassian for existing subscriptions, valid from {valid}, read on "
        "{read} at {source}. Discounts and apps are not counted.",
        "Prezzi pubblici di listino di Atlassian per gli abbonamenti in corso, validi dal {valid}, "
        "letti il {read} su {source}. Sconti e app non sono contati."),
    "cost_end": (
        "Atlassian makes Data Center read-only on 28 March 2029.",
        "Atlassian rende Data Center di sola lettura il 28 marzo 2029."),
    "how_made": ("How this was made", "Come è stato fatto"),
    "how_made_text": (
        "By Syna {version}, on this computer, from the backup alone. Nothing was sent anywhere. "
        "It is reckoned as if everybody with an address of their own had an account in Syna: "
        "invite them before the import.",
        "Da Syna {version}, su questo computer, dal solo backup. Nulla è stato inviato altrove. "
        "Il conto è fatto come se chiunque abbia un indirizzo suo avesse un account in Syna: "
        "vanno invitati prima dell'importazione."),
    "how_read": (
        "There was time to convert {converted} of {texts} texts, taken from everywhere in the "
        "backup, by the same code that imports them. What changes in a text is counted on those "
        "alone: on all of them it is more. Of the others only the macros and what is attached to "
        "them were looked at.",
        "C'è stato tempo per convertire {converted} testi su {texts}, presi da tutto il backup, "
        "con lo stesso codice che li importa. Ciò che cambia in un testo è contato solo su "
        "quelli: sul totale è di più. Degli altri sono state guardate solo le macro e ciò che "
        "hanno allegato."),
    "how_read_all": (
        "All {texts} texts were really converted, by the same code that imports them.",
        "Tutti i {texts} testi sono stati convertiti davvero, dallo stesso codice che li importa."),
    "made_from": (
        "{file}, {size}, {product} {version}, backup of {taken}. Made on {made}.",
        "{file}, {size}, {product} {version}, backup del {taken}. Fatto il {made}."),
    # The parity document.
    "parity_title": ("Parity of the import from {product}",
                     "Parità dell'importazione da {product}"),
    "parity_lead": (
        "{share} of {total} elements of the backup are in Syna the same. {changed} are there in "
        "another form and {missing} were left out, each with its reason.",
        "Il {share} di {total} elementi del backup è in Syna uguale. {changed} ci sono in altra "
        "forma e {missing} sono rimasti fuori, ognuno con il motivo."),
    "parity_off": (
        "{count} elements are not as the report of the import says, or were never in it. Look at "
        "them first: they are at the top of the list below.",
        "{count} elementi non sono come dice il rapporto dell'importazione, o non ci sono mai "
        "stati. Vanno guardati per primi: sono in cima all'elenco qui sotto."),
    "parity_off_none": (
        "Every element of the backup is in the report, and what was counted again agrees with it.",
        "Ogni elemento del backup è nel rapporto, e ciò che è stato ricontato concorda."),
    "not_checked": (
        "Not checked: how a page looks, who may write in it or run its project (only who may read "
        "it), punctuation the import itself may have lost, and what a * marks below, which is as "
        "the import reported it. Not told apart: a comment edited in the source after an earlier "
        "import had brought it in is listed as not the same, as if it had been edited here.",
        "Non è controllato: l'aspetto di una pagina, chi può scriverci o gestirne il progetto "
        "(solo chi può leggerla), la punteggiatura persa eventualmente dall'importazione stessa, "
        "e ciò che qui sotto ha un *, che è come l'ha riferito l'importazione. Non è distinto: "
        "un commento modificato nella fonte dopo che un'importazione precedente l'aveva portato "
        "qui risulta non uguale, come se fosse stato modificato qui."),
    "whose_rule": (
        "Who could read there is worked out for this document with a rule of its own, written from "
        "the documentation of Atlassian and not taken from the import: who could log in at all, "
        "who sees the space or browses the project, and the restrictions and security levels over "
        "it. Where the two rules do not agree, the element is among those that are not the same. "
        "Both start from one reading of the backup, which also turns into levels who may see an "
        "archived issue and who a status of a workflow lets in: a mistake there would be in both. "
        "People are matched by address alone.",
        "Chi là poteva leggere è ricavato per questo documento con una regola propria, scritta "
        "dalla documentazione di Atlassian e non presa dall'importazione: chi poteva accedere, chi "
        "vede lo spazio o il progetto, e le restrizioni e i livelli di sicurezza che ci sono "
        "sopra. Dove le due regole non concordano, l'elemento è tra quelli non uguali. Entrambe "
        "partono da una sola lettura del backup, che trasforma in livelli anche chi può vedere "
        "una issue archiviata e chi è ammesso dallo stato di un flusso di lavoro: un errore lì "
        "sarebbe in tutte e due. Le persone sono riconosciute solo dall'indirizzo."),
    "other_edition": (
        "Syna was updated between the import and this document, and carries a backup in another "
        "way now. So what is here is compared with the source alone: words, people, dates, "
        "values, files and readers. What somebody changed since in the look of a text, in "
        "elements that had already come across changed, or in what is around them, is not told.",
        "Tra l'importazione e questo documento Syna è stato aggiornato, e ora trasferisce un "
        "backup in un altro modo. Quindi ciò che è qui è confrontato solo con la fonte: parole, "
        "persone, date, valori, file e lettori. Non è detto ciò che qualcuno ha cambiato dopo "
        "nell'aspetto di un testo, in elementi già arrivati cambiati o in ciò che hanno "
        "attorno."),
    "elsewhere": (
        "An earlier import brought in {what} that show something which has changed in the source "
        "since: the title of another page, a text taken from it, a name, a link. Their text is not "
        "compared with what that import wrote, which cannot be worked out any more. None of their "
        "own words is missing, and Syna has no trace of anybody editing them.",
        "Un'importazione precedente ha portato qui {what} che mostrano qualcosa che nella fonte è "
        "cambiato dopo: il titolo di un'altra pagina, un testo preso da lì, un nome, un "
        "collegamento. Il loro testo non è confrontato con quello scritto da quell'importazione, "
        "che non si può più ricavare. Non manca nessuna delle loro parole, e in Syna non c'è "
        "traccia che qualcuno le abbia modificate."),
    "only_here": (
        "In the projects of this import there is also what the backup does not have: {what}. "
        "Somebody wrote it in Syna, whatever name and date it carries.",
        "Nei progetti di questa importazione c'è anche ciò che il backup non ha: {what}. "
        "L'ha scritto qualcuno in Syna, qualunque nome e data porti."),
    "readers_wider": ("elements read by somebody who could not read them in the source",
                      "elementi letti da qualcuno che nella fonte non poteva"),
    "readers_unsaid": ("of these, without an admin having said so",
                       "di questi, senza che un amministratore l'abbia detto"),
    "readers_fewer": ("elements read by fewer people than in the source",
                      "elementi letti da meno persone che nella fonte"),
    "words_lost": ("words of the source not found in Syna",
                   "parole della fonte non trovate in Syna"),
    "listed_below": ("elements that are not the same, all listed",
                     "elementi non uguali, tutti elencati"),
    "customer": ("Customer", "Cliente"),
    "integrator": ("Integrator", "Integratore"),
    "made_on": ("Date", "Data"),
    "source_site": ("Site", "Sito"),
    "backup": ("Backup", "Backup"),
    "backup_taken": ("Taken on", "Fatto il"),
    "backup_digest": ("SHA-256 of the backup", "SHA-256 del backup"),
    "made_with": ("Made with", "Fatto con"),
    "trial": (
        "This installation uses the public secret key of development. Anybody could have made "
        "this signature: the document is good for a trial and not for an acceptance.",
        "Questa installazione usa la chiave segreta pubblica di sviluppo. Chiunque potrebbe aver "
        "fatto questa firma: il documento va bene per una prova, non per un collaudo."),
    "recounted_note": (
        "Counted again from the backup and from the database of Syna. Of those with * only the "
        "report of the import is given.",
        "Ricontati dal backup e dal database di Syna. Di quelli con * c'è solo il rapporto "
        "dell'importazione."),
    "opened": (
        "Spaces or projects an admin opened to the whole workspace: {count}. Whoever is in it "
        "reads them, also who could not in the source: they are counted above.",
        "Spazi o progetti che un amministratore ha aperto a tutto lo spazio di lavoro: {count}. "
        "Li legge chiunque ne faccia parte, anche chi nella fonte non poteva: sono contati qui "
        "sopra."),
    "groups_matched": (
        "Groups the backup names without saying who is in them, for which the admin chose a group "
        "of Syna: {count}. That its people are the same is the word of the admin.",
        "Gruppi che il backup nomina senza dire chi ne fa parte, per cui l'amministratore ha "
        "scelto un gruppo di Syna: {count}. Che le persone siano le stesse lo dice "
        "l'amministratore."),
    "restriction_unknown": (
        "Restrictions of the source that do not say which page they are for: {count}. Those pages "
        "may be read here by more people than there, and this document cannot say which they are. "
        "An admin accepted it before the import.",
        "Restrizioni della fonte che non dicono per quale pagina sono: {count}. Quelle pagine "
        "qui potrebbero leggerle più persone che là, e questo documento non può dire quali sono. "
        "Un amministratore l'ha accettato prima dell'importazione."),
    "admins_see_name": (
        "Spaces or projects whose name is seen by an admin of the workspace who could not read "
        "them in the source: {count}. An admin of Syna sees that every project exists. The pages "
        "in them do not open for that admin.",
        "Spazi o progetti di cui vede il nome un amministratore dello spazio di lavoro che nella "
        "fonte non poteva leggerli: {count}. In Syna un amministratore vede che ogni progetto "
        "esiste. Le pagine che contengono non si aprono a quell'amministratore."),
    "states": ("What the words mean", "Cosa vogliono dire le parole"),
    "same_means": (
        "it is there now, with the words, the file and the date of the source.",
        "c'è adesso, con le parole, il file e la data della fonte."),
    "changed_means": ("it is there now, not in the form it had. The reason says how.",
                      "c'è adesso, non nella forma che aveva. Il motivo dice come."),
    "missing_means": ("it was not brought in. The reason says why.",
                      "non è stato portato. Il motivo dice perché."),
    "altered_means": (
        "what is in Syna now is not what the report says, because of the import or because "
        "somebody changed it since.",
        "ciò che è in Syna adesso non è ciò che dice il rapporto, per colpa dell'importazione o "
        "perché qualcuno l'ha cambiato dopo."),
    "unreported_means": ("it is in the backup and the import said nothing of it.",
                         "è nel backup e l'importazione non ne ha detto nulla."),
    "exceptions": ("What is not the same", "Cosa non è uguale"),
    "one_by_one": ("One by one", "Uno per uno"),
    "state": ("State", "Stato"),
    "why": ("Why", "Perché"),
    "id_in_source": ("Id in the source", "Id nella fonte"),
    "rest_in_json": ("{count} more are in parity.json, all of them.",
                     "Altri {count} sono in parity.json, tutti."),
    "signature": ("Signature", "Firma"),
    "signature_text": (
        "The document that counts is parity.json; this page shows it. It is signed with a key of "
        "the installation of Syna that made it. Anybody can check the signature and add up the "
        "totals again without Syna, with the script beside this page. Ask whoever gave it to you "
        "for their public key by another way, and compare it.",
        "Il documento che vale è parity.json; questa pagina lo mostra. È firmato con una chiave "
        "dell'installazione di Syna che l'ha fatto. Chiunque può controllare la firma e rifare le "
        "somme senza Syna, con lo script accanto a questa pagina. La chiave pubblica va chiesta "
        "per un'altra via a chi vi ha dato il documento, e confrontata."),
    "public_key": ("Public key", "Chiave pubblica"),
    "key_word": ("KEY", "CHIAVE"),
    "limits": ("What this does not prove", "Cosa questo documento non prova"),
    "limits_text": (
        "That the backup held everything that was in the source: it speaks of the backup only.\n"
        "How a page looks: words, files, dates and readers are compared, not colours and "
        "spacing.\n"
        "What happened in Syna after the date of the document.\n"
        "That whoever signed is honest: it proves that nobody changed the document since.",
        "Che il backup contenesse tutto ciò che c'era nella fonte: parla solo del backup.\n"
        "L'aspetto di una pagina: si confrontano parole, file, date e lettori, non colori e "
        "spazi.\n"
        "Cosa è successo in Syna dopo la data del documento.\n"
        "Che chi ha firmato sia onesto: prova che nessuno ha cambiato il documento da allora."),
}

_KINDS: dict[str, _Words] = {
    "space": ("Spaces", "Spazi"),
    "page": ("Pages and posts", "Pagine e post"),
    "version": ("Versions", "Versioni"),
    "comment": ("Comments", "Commenti"),
    "attachment": ("Files", "File"),
    "label": ("Labels", "Etichette"),
    "link": ("Links", "Link"),
    "macro": ("Macros", "Macro"),
    "restriction": ("Restrictions", "Restrizioni"),
    "template": ("Templates", "Modelli"),
    "person": ("People", "Persone"),
    "group": ("Groups", "Gruppi"),
    "project": ("Projects", "Progetti"),
    "issue": ("Issues", "Issue"),
    "value": ("Values of fields", "Valori dei campi"),
    "field": ("Fields", "Campi"),
    "issue_comment": ("Comments of issues", "Commenti delle issue"),
    "worklog": ("Work logged", "Ore registrate"),
    "change": ("Changes in the history", "Modifiche nella cronologia"),
    "issue_link": ("Links between issues", "Collegamenti tra issue"),
    "transition": ("Transitions", "Transizioni"),
    "rule": ("Workflow rules", "Regole dei flussi"),
    "sprint": ("Sprints", "Sprint"),
    "board": ("Boards", "Bacheche"),
    "filter": ("Saved filters", "Filtri salvati"),
    "automation_rule": ("Rules of Automation for Jira", "Regole di Automation for Jira"),
    "script": ("Scripts of ScriptRunner", "Script di ScriptRunner"),
}

# Why something is not the same, by its code. A test keeps every code of the import here.
_CODES: dict[str, _Words] = {
    # Who reads.
    "access.nobody": ("Nobody who could read it can be told by an address",
                      "Nessuno di chi poteva leggerlo è riconoscibile da un indirizzo"),
    "access.untold": ("The backup does not say who read it: an admin can open it to everybody",
                      "Il backup non dice chi lo leggeva: un amministratore può aprirlo a tutti"),
    "readers.no_address": ("Active accounts without an address of their own: they read only what "
                           "was open to everybody",
                           "Account attivi senza un indirizzo proprio: leggono solo ciò che era "
                           "aperto a tutti"),
    "readers.anonymous": ("Spaces or projects anybody could read without an account: in Syna an "
                          "account is needed",
                          "Spazi o progetti leggibili da chiunque senza account: in Syna serve un "
                          "account"),
    "readers.group_unknown": ("Groups the backup does not say who is in",
                              "Gruppi di cui il backup non dice i membri"),
    "readers.nobody": ("Pages or issues that would open for nobody, left out",
                       "Pagine o issue che non si aprirebbero a nessuno, escluse"),
    "readers.group_later": ("Restrictions for a group: who is in it now reads, who joins it later "
                            "has to be let in",
                            "Restrizioni per gruppo: legge chi ne fa parte ora, chi entra dopo va "
                            "fatto entrare"),
    "readers.archived": ("Archived issues, for who may browse the archive",
                         "Issue archiviate, per chi può sfogliare l'archivio"),
    # Spaces and pages.
    "space.not_chosen": ("Not chosen for this import", "Non scelto per questa importazione"),
    "space.description_left_out": ("The space is there, its description is not",
                                   "Lo spazio c'è, la sua descrizione no"),
    "space.already_here": ("An earlier import made it: what is new went on in it",
                           "C'era già da un'importazione precedente: ciò che è nuovo è andato lì"),
    "space.level_hides_it": ("Some of its readers have a lower level of confidentiality here",
                             "Alcuni dei suoi lettori qui hanno un livello di riservatezza più "
                             "basso"),
    "space.opened_by_admin": ("The admin opened it to the whole workspace, also to who had no "
                              "account there",
                              "L'amministratore l'ha aperto a tutto lo spazio di lavoro, anche a "
                              "chi là non aveva un account"),
    "page.already_here": ("An earlier import brought in its page, which is left as it is",
                          "La pagina era già arrivata con un'importazione precedente ed è lasciata "
                          "com'è"),
    "page.no_body": ("The backup has no text for it", "Il backup non ne ha il testo"),
    "page.text_changed": ("The words are there, some parts in another form",
                          "Le parole ci sono, alcune parti in altra forma"),
    "page.parent_changed": ("It is at the top: the page above did not come, or has other readers "
                            "here",
                            "È in cima: la pagina superiore non è arrivata, o qui ha altri "
                            "lettori"),
    "version.no_body": ("The backup has no text for this version",
                        "Il backup non ha il testo di questa versione"),
    "version.text_changed": ("The words are there, some parts in another form",
                             "Le parole ci sono, alcune parti in altra forma"),
    "version.note_cut": ("Its note was too long and is cut",
                         "La sua nota era troppo lunga ed è accorciata"),
    "label.as_text": ("Written at the end of the page", "Scritta in fondo alla pagina"),
    "plan.failed": ("Could not be worked out, and an import may stop on it: the log of the server "
                    "says which",
                    "Non è stato possibile calcolarlo, e un'importazione può fermarsi lì: il log "
                    "del server dice quale"),
    "forecast.failed": ("What an import would lose could not be worked out: here is only what the "
                        "backup leaves out",
                        "Non è stato possibile calcolare cosa perderebbe un'importazione: qui c'è "
                        "solo ciò che il backup lascia fuori"),
    "link.no_place": ("A link in code or under a picture, where none can be: an address not "
                      "shown there is under it",
                      "Un link nel codice o sotto un'immagine, dove non può stare: se l'indirizzo "
                      "non si legge lì, è sotto"),
    "link.not_found": ("What it points to is not in the backup: its words stay",
                       "Ciò a cui punta non è nel backup: restano le parole"),
    "link.hidden_from_some": ("Who may not open the page or the file sees that there is one, and "
                              "not its name",
                              "Chi non può aprire la pagina o il file vede che c'è, ma non il suo "
                              "nome"),
    "report.pages_left_out": ("Pages of a list that not everybody who reads it may read: they are "
                              "not in it",
                              "Pagine di un elenco che non tutti quelli che lo leggono possono "
                              "leggere: non ci sono"),
    "report.too_long": ("Rows of a list with more than fit here", "Righe di un elenco più lungo di "
                        "quanto ci sta qui"),
    "macro.changed": ("Its content is there in another form", "Il contenuto c'è in altra forma"),
    "macro.missing": ("A note in the page says its name", "Una nota nella pagina ne dice il nome"),
    "restriction.edit_as_lock": ("Who may edit is not told apart: the page is locked",
                                 "Chi può modificare non è distinto: la pagina è bloccata"),
    "restriction.group_as_people": ("Kept for the people who are in the group now",
                                    "Riservata alle persone che ora sono nel gruppo"),
    "restriction.unknown_holder": ("Names a group nobody describes: it lets in fewer people",
                                   "Cita un gruppo che nessuno descrive: fa entrare meno persone"),
    "template.text_changed": ("The words are there, some parts in another form",
                              "Le parole ci sono, alcune parti in altra forma"),
    "template.global": ("Of the whole site, and no space everybody reads was brought in",
                        "Dell'intero sito, e non è arrivato nessuno spazio che leggono tutti"),
    "template.no_space": ("Its space was not brought in", "Il suo spazio non è arrivato"),
    # Files.
    "attachment.not_in_backup": ("The file is not in the backup", "Il file non è nel backup"),
    "attachment.missing": ("The file is not in the backup", "Il file non è nel backup"),
    "attachment.none_given": ("The folder of the files was not given",
                              "La cartella dei file non è stata indicata"),
    "attachment.too_large": ("Larger than this installation accepts",
                             "Più grande di quanto questa installazione accetta"),
    "attachment.renamed": ("Its name had characters that cannot be shown",
                           "Il suo nome aveva caratteri che non si possono mostrare"),
    "attachment.already_here": ("An earlier import brought it in and somebody kept it: it stays "
                                "where it is, for who reads it there",
                                "L'aveva portato un'importazione precedente e qualcuno l'ha "
                                "tenuto: resta dov'è, per chi lo legge lì"),
    "attachment.damaged": ("The file is damaged in the backup", "Il file è rovinato nel backup"),
    # Comments.
    "comment.empty": ("It has no words", "Non ha parole"),
    "comment.passage_gone": ("The passage it was on is gone: it is on the whole page",
                             "Il passaggio su cui era non c'è più: è sull'intera pagina"),
    "comment.passage_hidden": ("The passage it was on may be of a part only some were shown: "
                               "it is on the whole page, without the passage",
                               "Il passaggio su cui era può essere di una parte mostrata solo ad "
                               "alcuni: è sull'intera pagina, senza il passaggio"),
    "comment.text_changed": ("The words are there, some parts in another form",
                             "Le parole ci sono, alcune parti in altra forma"),
    "comment.in_parts": ("Too long for one comment: it is in several, in a row",
                         "Troppo lungo per un commento: è in più commenti di seguito"),
    "comment.answers_in_line": ("An answer to an answer is in one line with the others",
                                "Una risposta a una risposta è in fila con le altre"),
    "comment.internal": ("Internal comments, for the team only",
                         "Commenti interni, solo per il team"),
    "worklog.as_comment": ("In a thread of the issue, as a comment",
                           "In una conversazione della issue, come commento"),
    # People.
    "person.by_hand": ("Matched by the admin: it signs what they wrote and opens nothing",
                       "Abbinata dall'amministratore: firma ciò che ha scritto e non apre nulla"),
    "person.inactive": ("Was not active there: only the name stays on what they wrote",
                        "Là non era attiva: resta solo il nome su ciò che ha scritto"),
    "person.not_said_active": ("The backup does not say whether they could still log in, and "
                               "nobody said it: only the name stays on what they wrote",
                               "Il backup non dice se poteva ancora accedere, e nessuno lo ha "
                               "detto: resta solo il nome su ciò che ha scritto"),
    "person.no_account": ("No account in Syna yet: enters by the same address",
                          "Ancora senza account in Syna: entra con lo stesso indirizzo"),
    "person.no_address": ("The backup has no address for them", "Il backup non ne ha l'indirizzo"),
    "person.shared_address": ("Shares the address with somebody else",
                              "Condivide l'indirizzo con qualcun altro"),
    "group.as_people": ("The people who are in it now", "Le persone che ora ne fanno parte"),
    "group.unknown_people": ("The backup does not say who is in it",
                             "Il backup non dice chi ne fa parte"),
    # What the reader of a backup says it does not carry, whatever the import chooses.
    "page.draft": ("Drafts nobody published", "Bozze mai pubblicate"),
    "blog.draft": ("Drafts of posts nobody published", "Bozze di post mai pubblicate"),
    "page.unpublished_changes": ("Changes somebody was writing and did not publish",
                                 "Modifiche che qualcuno scriveva e non ha pubblicato"),
    "blog.unpublished_changes": ("Changes to a post somebody was writing and did not publish",
                                 "Modifiche a un post che qualcuno scriveva e non ha pubblicato"),
    "page.trash": ("Pages in the trash", "Pagine nel cestino"),
    "blog.trash": ("Posts in the trash", "Post nel cestino"),
    "page.unknown_status": ("Pages in a state we do not know", "Pagine in uno stato sconosciuto"),
    "page.space_missing": ("Pages whose space is not in the backup",
                           "Pagine il cui spazio non è nel backup"),
    "page.archived": ("Archived pages, brought in as the others",
                      "Pagine archiviate, portate come le altre"),
    "page.same_title": ("Pages of a space with the same title: links by title go to the first",
                        "Pagine di uno spazio con lo stesso titolo: i link per titolo vanno alla "
                        "prima"),
    "page.cycle": ("Pages each inside the other: one was put at the top",
                   "Pagine una dentro l'altra: una è stata messa in cima"),
    "body.cut": ("Texts too long to be read whole", "Testi troppo lunghi per leggerli interi"),
    "body.missing": ("The backup has no text for them", "Il backup non ne ha il testo"),
    "body.several": ("More than one text for the same page: the last one is taken",
                     "Più testi per la stessa pagina: è preso l'ultimo"),
    "body.unplaced": ("Texts of nothing that is in the backup",
                      "Testi di qualcosa che non è nel backup"),
    "version.missing": ("Versions a page names and the backup does not have",
                        "Versioni che una pagina cita e il backup non ha"),
    "version.deleted": ("Versions somebody deleted", "Versioni che qualcuno ha cancellato"),
    "version.page_missing": ("Versions of pages that are not in the backup",
                             "Versioni di pagine che non sono nel backup"),
    "comment.earlier_version": ("Earlier versions of comments: the last one is brought in",
                                "Versioni precedenti dei commenti: è portata l'ultima"),
    "comment.trash": ("Comments in the trash", "Commenti nel cestino"),
    "comment.draft": ("Comments nobody published", "Commenti mai pubblicati"),
    "comment.unknown_status": ("Comments in a state we do not know",
                               "Commenti in uno stato sconosciuto"),
    "comment.page_missing": ("Comments of pages that are not in the backup",
                             "Commenti di pagine che non sono nel backup"),
    "comment.on_attachment": ("Comments on a file: they are among those of its page",
                              "Commenti su un file: sono tra quelli della sua pagina"),
    "comment.elsewhere": ("Comments on something that is not a page",
                          "Commenti su qualcosa che non è una pagina"),
    "comment.parent_missing": ("Answers to a comment that is not there: they stand alone",
                               "Risposte a un commento che non c'è: stanno da sole"),
    "attachment.trash": ("Files in the trash", "File nel cestino"),
    "attachment.page_missing": ("Files of pages that are not in the backup",
                                "File di pagine che non sono nel backup"),
    "attachment.elsewhere": ("Files of something that is not a page",
                             "File di qualcosa che non è una pagina"),
    "attachment.version_deleted": ("Versions of files somebody deleted",
                                   "Versioni di file che qualcuno ha cancellato"),
    "attachment.unlisted": ("Files of the backup nothing names",
                            "File del backup che nulla cita"),
    "label.personal": ("Labels one person kept for themselves",
                       "Etichette che una persona teneva per sé"),
    "label.system": ("Labels of the product itself", "Etichette del prodotto stesso"),
    "label.elsewhere": ("Labels of something that is not carried",
                        "Etichette di qualcosa che non passa"),
    "space.labels": ("Categories of spaces", "Categorie degli spazi"),
    "space.logo": ("Pictures of spaces", "Immagini degli spazi"),
    "space.unreadable": ("Spaces the backup describes only in part",
                         "Spazi che il backup descrive solo in parte"),
    "space.home_missing": ("Spaces whose home page is not in the backup",
                           "Spazi la cui pagina iniziale non è nel backup"),
    "permission.of_site": ("Permissions on the whole site: Syna has its own roles",
                           "Permessi sull'intero sito: Syna ha i suoi ruoli"),
    "permission.unknown_holder": ("Permissions of somebody we cannot tell: they open nothing",
                                  "Permessi di qualcuno non riconoscibile: non aprono nulla"),
    "permission.space_missing": ("Permissions on spaces that are not in the backup",
                                 "Permessi su spazi che non sono nel backup"),
    "restriction.empty": ("Restrictions for nobody at all", "Restrizioni per nessuno"),
    "restriction.incomplete": ("Restrictions the backup does not tell whole: nobody is let in by "
                               "them",
                               "Restrizioni che il backup non dice per intero: non fanno entrare "
                               "nessuno"),
    "restriction.unknown_mode": ("Restrictions of a kind we do not know",
                                 "Restrizioni di un tipo sconosciuto"),
    "template.earlier_version": ("Earlier versions of templates", "Versioni precedenti dei "
                                 "modelli"),
    "group.unknown": ("Groups the backup does not say who is in",
                      "Gruppi di cui il backup non dice i membri"),
    "group.nested_off": ("Groups inside groups, in a directory that does not use them",
                         "Gruppi dentro gruppi, in una directory che non li usa"),
    "person.unknown": ("People named somewhere and not described",
                       "Persone citate e non descritte"),
    "person.profile": ("Profiles of people", "Profili delle persone"),
    "like": ("Likes", "Mi piace"),
    "watch": ("Who follows what", "Chi segue cosa"),
    "favourite": ("Favourites of people", "Preferiti delle persone"),
    "link.derived": ("Lists of links, which Syna works out by itself",
                     "Elenchi di link, che Syna ricava da sé"),
    "link.referral": ("Lists of the sites that point here", "Elenchi dei siti che puntano qui"),
    "settings": ("Settings of the product", "Impostazioni del prodotto"),
    "system": ("What the product keeps for its own work", "Ciò che il prodotto tiene per sé"),
    "file.skipped": ("Files of the backup that cannot be read safely",
                     "File del backup che non si possono leggere in sicurezza"),
    "file.not_read": ("Files and folders of the backup of other parts of the product",
                      "File e cartelle del backup di altre parti del prodotto"),
    "class.unknown": ("Kinds of data we do not know, of apps mostly",
                      "Tipi di dati sconosciuti, per lo più di app"),
    "space.parents_missing": ("Pages under a page that is not in the backup: they are at the top",
                              "Pagine sotto una pagina che non è nel backup: sono in cima"),
    "page.parent_missing": ("The page above is not in the backup: it is at the top",
                            "La pagina superiore non è nel backup: è in cima"),
    "page.parent_not_carried": ("The page above is in the trash, a draft or of another space: it "
                                "moved up, with the restrictions of that one",
                                "La pagina superiore è nel cestino, una bozza o di un altro "
                                "spazio: è salita, con le restrizioni di quella"),
    "dates.timezone_guessed": ("The time zone of the server is guessed from its short name",
                               "Il fuso orario del server è dedotto dalla sigla"),
    "dates.timezone_unknown": ("The backup does not say the time zone of the server: UTC is taken",
                               "Il backup non dice il fuso orario del server: è preso UTC"),
    "time.zone_assumed": ("The backup does not say the time zone of the server for sure",
                          "Il backup non dice con certezza il fuso orario del server"),
    "person.only_admin": ("Administrators of Confluence without the permission to use it, by "
                          "themselves or by a group: they read nothing",
                          "Amministratori di Confluence senza il permesso di usarlo, né proprio "
                          "né di un gruppo: non leggono nulla"),
    "person.without_access": ("Active accounts that could not log in to the product (in Jira, in "
                              "no group with access to an application): they read nothing",
                              "Account attivi che non potevano accedere al prodotto (in Jira, in "
                              "nessun gruppo con accesso a un'applicazione): non leggono nulla"),
    "application.access_unknown": ("The backup does not say who could log in to Jira: nobody "
                                   "comes in until an admin opens a project",
                                   "Il backup non dice chi poteva accedere a Jira: non entra "
                                   "nessuno finché un amministratore non apre un progetto"),
    "person.several_directories": ("People in more than one directory: the one that counts is "
                                   "taken",
                                   "Persone in più directory: è presa quella che vale"),
    "person.attribute": ("Technical details of accounts", "Dettagli tecnici degli account"),
    "group.attribute": ("Technical details of groups", "Dettagli tecnici dei gruppi"),
    "group.role": ("Roles of an old kind, which the product itself no longer used",
                   "Ruoli di vecchio tipo, che il prodotto stesso non usava più"),
    "group.member_not_used": ("Members of groups that did not count in the source",
                              "Membri di gruppi che nella fonte non contavano"),
    "group.nested_unknown": ("People who are in a group only through another group: the backup "
                             "does not say whether that counted, so it does not",
                             "Persone che stanno in un gruppo solo attraverso un altro gruppo: il "
                             "backup non dice se contava, quindi non conta"),
    "group.status_unknown": ("Groups the backup does not say are in use: nobody reads through them",
                             "Gruppi di cui il backup non dice se sono in uso: nessuno legge "
                             "grazie a loro"),
    "page.status_unknown": ("Pages that may be a draft or in the trash: they open for nobody",
                            "Pagine che possono essere una bozza o nel cestino: non si aprono a "
                            "nessuno"),
    "permission.unknown_class": ("Permissions of a kind we do not know",
                                 "Permessi di un tipo che non conosciamo"),
    "person.status_assumed": ("The backup does not say who had left: nobody it names comes in "
                              "until an admin says that they could still log in",
                              "Il backup non dice chi era andato via: nessuno di quelli che nomina "
                              "entra finché un amministratore non dice che potevano ancora "
                              "accedere"),
    "person.status_unknown": ("Accounts the backup does not say are active: they read nothing",
                              "Account di cui il backup non dice se sono attivi: non leggono "
                              "nulla"),
    "restriction.of_version": ("Restrictions of an old version of a page, which no longer counted",
                               "Restrizioni di una vecchia versione di una pagina, che non "
                               "contavano più"),
    "restriction.unknown_page": ("Restrictions that do not say which page they are for",
                                 "Restrizioni che non dicono per quale pagina sono"),
    "template.space_missing": ("Templates whose space is not in the backup",
                               "Modelli il cui spazio non è nel backup"),
    "restriction.unplaced": ("Restrictions of something that is not in the backup",
                             "Restrizioni su qualcosa che non è nel backup"),
    "permission.off": ("Permissions that were switched off", "Permessi che erano disattivati"),
    "label.unreadable": ("Labels the backup describes only in part",
                         "Etichette che il backup descrive solo in parte"),
    "object.unreadable": ("Data the backup describes only in part",
                          "Dati che il backup descrive solo in parte"),
    "content.of_app": ("Content that belongs to an app", "Contenuti che appartengono a un'app"),
    "property": ("Settings of pages kept by the product or by an app",
                 "Impostazioni di pagine tenute dal prodotto o da un'app"),
    "relation": ("Relations between people and pages kept by the product",
                 "Relazioni tra persone e pagine tenute dal prodotto"),
    "attachment.draft": ("Files of something nobody published",
                         "File di qualcosa che nessuno ha pubblicato"),
    "attachment.unknown_status": ("Files in a state we do not know",
                                  "File in uno stato sconosciuto"),
    "blog.space_missing": ("Posts whose space is not in the backup",
                           "Post il cui spazio non è nel backup"),
    "blog.unknown_status": ("Posts in a state we do not know", "Post in uno stato sconosciuto"),
    # What the text of a page or a comment left behind.
    "comment.block": ("Something a comment cannot hold", "Qualcosa che un commento non può tenere"),
    "comment.link": ("A link a comment cannot hold: its words stay",
                     "Un link che un commento non può tenere: restano le parole"),
    "comment.picture": ("A picture in a comment: its name stays",
                        "Un'immagine in un commento: resta il nome"),
    "image.address": ("A picture whose address leads nowhere",
                      "Un'immagine il cui indirizzo non porta a nulla"),
    "image.link": ("A picture that was a link: the address is under it",
                   "Un'immagine che era un link: l'indirizzo è sotto"),
    "layout.nested": ("Columns inside columns: one under the other",
                      "Colonne dentro colonne: una sotto l'altra"),
    "link.address": ("A link to an address that is not safe to open: its words stay",
                     "Un link a un indirizzo che non è sicuro aprire: restano le parole"),
    "link.anchor": ("A link to a point of a page: it leads to the page",
                    "Un link a un punto di una pagina: porta alla pagina"),
    "link.missing": ("A link to something that did not come: it leads to the old address",
                     "Un link a qualcosa che non è arrivato: porta al vecchio indirizzo"),
    "link.shortcut": ("A short link the site had set up: its words stay",
                      "Un link breve impostato nel sito: restano le parole"),
    "link.unknown": ("A link of a kind we do not know: its words stay",
                     "Un link di un tipo che non conosciamo: restano le parole"),
    "style.script": ("Words above or below the line", "Parole ad apice o a pedice"),
    "table.as_layout": ("A table used to place things side by side: it is columns",
                        "Una tabella usata per affiancare cose: sono colonne"),
    "table.cell_block": ("Something a cell cannot hold: it is under the table",
                         "Qualcosa che una cella non può tenere: è sotto la tabella"),
    "table.nested": ("A table inside another: it is under it",
                     "Una tabella dentro un'altra: è sotto"),
    "table.too_large": ("A table with more cells than a page has room for: each row is one line "
                        "of text with all its words",
                        "Una tabella con più celle di quante ne tenga una pagina: ogni riga è una "
                        "riga di testo con tutte le sue parole"),
    "template.placeholder": ("What a template asks to write there", "Ciò che un modello chiede di "
                             "scrivere lì"),
    "text.hidden": ("A text with parts kept from some readers could not be read: it is left out",
                    "Un testo con parti riservate ad alcuni non si è potuto leggere: resta fuori"),
    "text.too_long": ("Longer than a page has room for: only its beginning is here, up to a "
                      "million characters at most",
                      "Più lungo di quanto entra in una pagina: qui c'è solo l'inizio, al massimo "
                      "un milione di caratteri"),
    "text.failed": ("Only the words of this text could be kept",
                    "Di questo testo si sono potute tenere solo le parole"),
    "user.unknown": ("A mention of somebody the backup does not name",
                     "Una menzione di qualcuno che il backup non nomina"),
    "user.without_account": ("A mention of somebody without an account here: their name stays",
                             "Una menzione di chi non ha un account qui: resta il nome"),
    "group.matched_by_admin": ("The admin said who is in it", "L'amministratore ha detto chi ne fa "
                               "parte"),
    "macro.unknown": ("A macro we do not know: a note says its name",
                      "Una macro che non conosciamo: una nota ne dice il nome"),
    "comment.unknown_holder": ("Comments for a role that does not exist: nobody reads them",
                               "Commenti per un ruolo che non esiste: non li legge nessuno"),
    "worklog.unknown_holder": ("Work logs for a role that does not exist: nobody reads them",
                               "Ore registrate per un ruolo che non esiste: non le legge nessuno"),
    # Jira: who may read.
    "directory.active_unknown": ("Directories the backup does not say are in use: their accounts "
                                 "read nothing",
                                 "Directory di cui il backup non dice se sono in uso: i loro "
                                 "account non leggono nulla"),
    "directory.order_unknown": ("Accounts in more than one directory, without saying which comes "
                                "first: they are in no group",
                                "Account in più directory, senza dire quale viene prima: non sono "
                                "in nessun gruppo"),
    "directory.unknown": ("Accounts of a directory that is not in the backup: they read nothing",
                          "Account di una directory che non è nel backup: non leggono nulla"),
    "person.active_unknown": ("Accounts the backup does not say are active: they read nothing",
                              "Account di cui il backup non dice se sono attivi: non leggono "
                              "nulla"),
    "person.no_key": ("Accounts that never did anything in Jira",
                      "Account che in Jira non hanno mai fatto nulla"),
    "group.active_unknown": ("Groups the backup does not say are in use: nobody reads through them",
                             "Gruppi di cui il backup non dice se sono in uso: nessuno legge "
                             "grazie a loro"),
    "group.nested_assumed": ("People who are in a group through another group: they count, as the "
                             "admin said",
                             "Persone che stanno in un gruppo attraverso un altro gruppo: contano, "
                             "come ha detto l'amministratore"),
    "permission.no_scheme": ("Projects without permissions in the backup: nobody reads them",
                             "Progetti senza permessi nel backup: non li legge nessuno"),
    "permission.scheme_empty": ("Projects whose permissions are given to nobody",
                                "Progetti i cui permessi non sono dati a nessuno"),
    "role.unknown_actor": ("Roles given to a kind of people we do not know: it lets nobody in",
                           "Ruoli dati a un tipo di persone che non conosciamo: non fa entrare "
                           "nessuno"),
    "security.unknown_holder": ("Security levels for a kind of people we do not know: it lets "
                                "nobody in",
                                "Livelli di sicurezza per un tipo di persone che non conosciamo: "
                                "non fa entrare nessuno"),
    "security.level_missing": ("Issues with a security level that is not in the backup: nobody "
                               "reads them",
                               "Issue con un livello di sicurezza che non è nel backup: non le "
                               "legge nessuno"),
    "security.level_empty": ("Security levels given to nobody",
                             "Livelli di sicurezza dati a nessuno"),
    "issue.archived": ("Archived issues: read by who could browse the archive",
                       "Issue archiviate: le legge chi poteva sfogliare l'archivio"),
    "issue.archived_unclear": ("Issues that may be archived: taken as archived",
                               "Issue forse archiviate: considerate archiviate"),
    "workflow.browse_by_status": ("Issues whose status decided who reads them: here the readers "
                                  "are those of today, also when the status changes",
                                  "Issue il cui stato decideva chi le legge: qui i lettori sono "
                                  "quelli di oggi, anche se lo stato cambia"),
    "workflow.browse_unknown": ("Issues whose workflow may keep people out, and we cannot read "
                                "how: they open for nobody",
                                "Issue il cui flusso può escludere qualcuno, e non si legge come: "
                                "non si aprono a nessuno"),
    "workflow.browse_unplaced": ("Rules of a workflow on who reads, without the status they are "
                                 "for",
                                 "Regole di un flusso su chi legge, senza lo stato a cui si "
                                 "riferiscono"),
    "filter.share_not_carried": ("Filters shared with people we cannot tell",
                                 "Filtri condivisi con persone che non si riconoscono"),
    # Jira: projects and issues.
    "project.not_chosen": ("Not chosen for this import", "Non scelto per questa importazione"),
    "project.already_here": ("An earlier import made it: what is new went on in it",
                             "C'era già da un'importazione precedente: ciò che è nuovo è andato "
                             "lì"),
    "project.was_public": ("Anyone read it there without logging in: here only who could log in "
                           "reads it, and an admin can open it to the workspace",
                           "Là lo leggeva chiunque senza accedere: qui lo legge solo chi poteva "
                           "accedere, e un amministratore può aprirlo allo spazio di lavoro"),
    "project.level_hides_it": ("Some of its readers have a lower level of confidentiality here",
                               "Alcuni dei suoi lettori qui hanno un livello di riservatezza più "
                               "basso"),
    "project.opened_by_admin": ("The admin opened it to the whole workspace, also to who had no "
                                "account there",
                                "L'amministratore l'ha aperto a tutto lo spazio di lavoro, anche a "
                                "chi là non aveva un account"),
    "project.database_gone": ("The database of an earlier import is not there any more",
                              "Il database di un'importazione precedente non c'è più"),
    "issue.text_changed": ("The words are there, some parts in another form",
                           "Le parole ci sono, alcune parti in altra forma"),
    "issue.value_left_out": ("The issue is there, some of its fields did not fit",
                             "L'issue c'è, alcuni suoi campi non ci stavano"),
    "issue.already_here": ("Here from an earlier import, and left as it is: what the source has "
                           "since then is not here",
                           "Qui da un'importazione precedente e lasciata com'è: ciò che la fonte "
                           "ha da allora non c'è"),
    "issue.readers_changed": ("The database it goes in is read by fewer people now",
                              "Il database in cui va ora lo leggono meno persone"),
    "issue.number_taken": ("Its number was taken here: it has another, and its old key leads to it",
                           "Il suo numero qui era preso: ne ha un altro, e la vecchia chiave porta "
                           "lì"),
    "issue.no_project": ("Issues of a project that is not in the backup",
                         "Issue di un progetto che non è nel backup"),
    "row.no_issue": ("Comments, values and links of issues that are not in the backup",
                     "Commenti, valori e link di issue che non sono nel backup"),
    "row.broken": ("Rows of the backup that cannot be read", "Righe del backup che non si leggono"),
    "text.cut": ("Texts longer than a limit of the import, cut there",
                 "Testi più lunghi di un limite dell'importazione, tagliati lì"),
    "change.long_text_cut": ("The change is in the history, a long text in it is cut",
                             "La modifica è nella cronologia, un testo lungo è tagliato"),
    "comment.on_file": ("A comment on a file: it is on the page, with the name of the file",
                        "Commento a un file: è sulla pagina, con il nome del file"),
    # Jira: fields.
    "field.as_text": ("Kept as text", "Tenuto come testo"),
    "field.options_as_text": ("Too many options for a list: kept as text",
                              "Troppe opzioni per un elenco: tenuto come testo"),
    "field.words_kept": ("Kept as text: a list would show its options to who cannot read the "
                         "issues they are in",
                         "Tenuto come testo: un elenco mostrerebbe le sue opzioni a chi non legge "
                         "le issue in cui stanno"),
    "field.option_renamed": ("Two options had one name: one is told apart by a number",
                             "Due opzioni avevano lo stesso nome: una si distingue con un numero"),
    "field.two_levels_as_one": ("Two lists one inside the other, as one list with both words",
                                "Due elenchi uno dentro l'altro, come uno solo con le due parole"),
    "field.people_as_names": ("People with an account are people, the others are names in a field "
                              "of their own",
                              "Chi ha un account è una persona, gli altri sono nomi in un campo a "
                              "parte"),
    "field.long_in_page": ("Texts too long for a field are in the page of the issue",
                           "I testi troppo lunghi per un campo sono nella pagina dell'issue"),
    "field.votes_as_number": ("How many voted, not who", "Quanti hanno votato, non chi"),
    "field.watchers_left_out": ("Who watches an issue: people choose again what to follow",
                                "Chi osserva un'issue: ognuno sceglie di nuovo cosa seguire"),
    "field.rank_as_order": ("The order given by hand is the order of the rows",
                            "L'ordine dato a mano è l'ordine delle righe"),
    "field.never_used": ("No issue that comes has a value in it",
                         "Nessuna issue che arriva ha un valore"),
    "field.other_projects_apart": ("Links to issues of other projects are in a field of their own",
                                   "I link a issue di altri progetti sono in un campo a parte"),
    "field.first_relations_shown": ("Some issues have more links than a field shows: all are in "
                                    "their pages",
                                    "Alcune issue hanno più link di quanti un campo ne mostra: "
                                    "tutti sono nelle loro pagine"),
    "field.project_by_key": ("Projects that some of its readers may not open, by their key and "
                             "not by their name",
                             "Progetti che alcuni di chi lo legge non possono aprire, con la "
                             "chiave e non con il nome"),
    "field.version_by_id": ("Versions of another project that some of its readers may not see, by "
                            "their number and not by their name",
                            "Versioni di un altro progetto che alcuni di chi lo legge non possono "
                            "vedere, con il numero e non con il nome"),
    "field.option_by_id": ("Options that another project has for this list, on issues that some "
                           "of its readers may not see, by their number and not by their name",
                           "Voci che un altro progetto ha per questo elenco, su issue che alcuni "
                           "di chi lo legge non possono vedere, con il numero e non con il nome"),
    "field.missing": ("Values of a field that is not in the backup",
                      "Valori di un campo che non è nel backup"),
    "field.computed": ("Worked out by a script each time: there is no value to bring",
                       "Calcolato ogni volta da uno script: non c'è un valore da portare"),
    "field.of_app": ("Of an app: its values as the app keeps them, which may not be how it showed "
                     "them",
                     "Di un'app: i valori come li tiene l'app, che possono non essere come li "
                     "mostrava"),
    "field.option_missing": ("Values whose option is not in the backup",
                             "Valori la cui opzione non è nel backup"),
    # Jira: workflows.
    "transition.condition_left_out": ("Not checked here: a condition on who may do it, or when",
                                      "Qui non si controlla: una condizione su chi può farlo, o "
                                      "quando"),
    "transition.validator_left_out": ("Not checked here: something a person had to fill in or do "
                                      "first",
                                      "Qui non si controlla: qualcosa da compilare o fare prima"),
    "transition.function_left_out": ("Not done here: something Jira did by itself after it",
                                     "Qui non succede: qualcosa che Jira faceva da solo dopo"),
    "transition.without_rules": ("The transition is there, one or more of its rules are not",
                                 "La transizione c'è, una o più delle sue regole no"),
    "transition.for_admins": ("Nobody who may do it has an account here: only the admins do it",
                              "Nessuno di chi può farla ha un account qui: la fanno solo gli "
                              "amministratori"),
    "transition.people_away": ("Some who may do it have no account here",
                               "Alcuni di chi può farla non hanno un account qui"),
    "transition.stays": ("It led to the status it started from: it opened a form or ran a script",
                         "Portava allo stato da cui partiva: apriva un modulo o eseguiva uno "
                         "script"),
    "transition.status_gone": ("Its status is not in the backup, or no issue can have it",
                               "Il suo stato non è nel backup, o nessuna issue può averlo"),
    "transition.too_many": ("More transitions than a database takes: any status leads to any other",
                            "Più transizioni di quante ne tenga un database: da ogni stato si va a "
                            "ogni altro"),
    "workflow.gone": ("The workflow is not in the backup: any status leads to any other",
                      "Il flusso non è nel backup: da ogni stato si va a ogni altro"),
    "workflow.broken": ("Workflows that cannot be read", "Flussi di lavoro che non si leggono"),
    "workflow.missing": ("Workflows that are used and are not in the backup",
                         "Flussi di lavoro usati che non sono nel backup"),
    "workflow.built_in": ("The workflow Jira has of its own, which a backup does not describe",
                          "Il flusso di lavoro proprio di Jira, che un backup non descrive"),
    "workflow.draft": ("Drafts of workflows, never published",
                       "Bozze di flussi di lavoro, mai pubblicate"),
    "workflow.no_status": ("Steps of a workflow without a status",
                           "Passi di un flusso di lavoro senza uno stato"),
    "workflow.no_action": ("Transitions a workflow names and does not describe",
                           "Transizioni che un flusso nomina e non descrive"),
    "workflow.no_target": ("Transitions that do not say where they lead",
                           "Transizioni che non dicono dove portano"),
    "workflow.status_permissions": ("Permissions a status adds or takes away, as not to edit once "
                                    "closed",
                                    "Permessi che uno stato dà o toglie, come non modificare dopo "
                                    "la chiusura"),
    # Jira: links, sprints, boards, filters.
    "issue_link.not_here": ("The issue it leads to does not come",
                            "L'issue a cui porta non arriva"),
    "issue_link.other_project": ("It leads to another project: it is in the field for those",
                                 "Porta a un altro progetto: è nel campo per quelli"),
    "sprint.gone": ("Issues name it, the backup does not have it",
                    "Le issue lo nominano, il backup non lo ha"),
    "sprint.without_issues": ("None of the issues that come was in it",
                              "Nessuna delle issue che arrivano ne faceva parte"),
    "board.no_project": ("We cannot tell which projects it shows",
                         "Non si capisce quali progetti mostra"),
    "board.private": ("Its filter was for fewer people than the project: a plain board is there",
                      "Il suo filtro era per meno persone del progetto: c'è una bacheca semplice"),
    "board.column_per_status": ("A column for each status, where one held several",
                                "Una colonna per ogni stato, dove una ne teneva più di uno"),
    "board.all_sprints": ("It shows every sprint, not only the one going on",
                          "Mostra tutti gli sprint, non solo quello in corso"),
    "board.filter_left_out": ("The board is there and shows everything: its filter cannot be said "
                              "here",
                              "La bacheca c'è e mostra tutto: il suo filtro qui non si può dire"),
    "board.whole_days": ("Its filter counts in whole days, where it had hours",
                         "Il suo filtro conta in giorni interi, dove aveva ore"),
    "board.order_changed": ("The order of its filter is in part another",
                            "L'ordine del suo filtro è in parte un altro"),
    "filter.private": ("For fewer people than the project: a view would show it to all of them",
                       "Per meno persone del progetto: una vista lo mostrerebbe a tutte"),
    "filter.unreadable": ("Its query cannot be read", "La sua ricerca non si legge"),
    "filter.no_project": ("It is of no project: a view is of one",
                          "Non è di un progetto: una vista è di uno"),
    "filter.not_as_view": ("It asks for something a view cannot say",
                           "Chiede qualcosa che una vista non può dire"),
    "filter.whole_days": ("It counts in whole days, where it had hours",
                          "Conta in giorni interi, dove aveva ore"),
    "filter.order_changed": ("The order is in part another", "L'ordine è in parte un altro"),
    "filter.one_view_each": ("It was of several projects: each has a view of it",
                             "Era di più progetti: ognuno ne ha una vista"),
    # Jira: apps.
    "automation.no_equal": ("Nothing of the kind in Syna", "Niente del genere in Syna"),
    "automation.scripts": ("Scripts of ScriptRunner: nothing translates a program, so what they do "
                           "has to be made again here",
                           "Script di ScriptRunner: nessuno traduce un programma, quindi quello "
                           "che fanno va rifatto qui"),
    "automation.rules": ("Rules of Automation for Jira: they have to be made again here, as "
                         "automations",
                         "Regole di Automation for Jira: vanno rifatte qui, come automazioni"),
    "automation.rule": ("Rules of Automation for Jira, to make again in Syna",
                        "Regole di Automation for Jira, da rifare in Syna"),
    "script.workflow": ("Scripts in workflows: nothing translates a program",
                        "Script nei flussi di lavoro: nessuno strumento traduce un programma"),
    "script.settings": ("Scripts of ScriptRunner: nothing translates a program",
                        "Script di ScriptRunner: nessuno strumento traduce un programma"),
    "table.not_read": ("Data of an app, or of a part of Jira we do not bring",
                       "Dati di un'app, o di una parte di Jira che non portiamo"),
    "table.internal": ("Data Jira keeps for itself", "Dati che Jira tiene per sé"),
    # What the recount finds.
    "now.readers": ("Somebody reads it who could not in the source",
                    "Lo legge qualcuno che nella fonte non poteva"),
    "now.gone": ("It is not in Syna any more", "Non è più in Syna"),
    "now.elsewhere": ("It shows something of another page or of a person that changed in the "
                      "source after it came here: not compared with what the import wrote",
                      "Mostra qualcosa di un'altra pagina o di una persona che nella fonte è "
                      "cambiato dopo: non confrontato con ciò che l'importazione ha scritto"),
    "now.there": ("It is in Syna, though the report says it is not",
                  "È in Syna, anche se il rapporto dice di no"),
    "now.trashed": ("It is in the trash", "È nel cestino"),
    "now.text": ("Its text is not the one the import wrote",
                 "Il testo non è quello scritto dall'importazione"),
    "now.title": ("Its title is another", "Il titolo è un altro"),
    "now.at": ("Its date is another", "La data è un'altra"),
    "now.parent": ("It is in another place of the tree", "È in un altro punto dell'albero"),
    "now.of": ("It is on another page", "È su un'altra pagina"),
    "now.away": ("Who opens its page or its issue does not find it there: it was taken off, or "
                 "moved elsewhere",
                 "Chi apre la sua pagina o la sua issue non ce lo trova: è stato tolto o spostato"),
    "now.file": ("The file is not that of the backup, or cannot be read",
                 "Il file non è quello del backup, o non si legge"),
    "now.values": ("Values are not those the import wrote",
                   "Ci sono valori diversi da quelli scritti dall'importazione"),
    "now.number": ("Its number is another", "Il numero è un altro"),
    "now.author": ("It is signed by somebody else than in the source",
                   "È firmato da una persona diversa da quella della fonte"),
    "now.content": ("The words are those, and something in them is not: the address of a link, "
                    "who is mentioned, how a passage is written",
                    "Le parole sono quelle, ma qualcosa dentro no: l'indirizzo di un collegamento, "
                    "chi è menzionato, com'è scritto un passaggio"),
    "now.fields": ("Its fields, their options or its statuses are not those the import made",
                   "I campi, le loro opzioni o gli stati non sono quelli fatti "
                   "dall'importazione"),
    "now.views": ("A board or a view is not as the import made it",
                  "Una bacheca o una vista non è come l'ha fatta l'importazione"),
    "now.sprints": ("A sprint is not as the import made it",
                    "Uno sprint non è come l'ha fatto l'importazione"),
    "now.templates": ("A template is not as the import made it",
                      "Un modello non è come l'ha fatto l'importazione"),
    "now.extra": ("A page the import added, as that of the posts or of the versions, is not as "
                  "it made it",
                  "Una pagina aggiunta dall'importazione, come quella dei post o delle versioni, "
                  "non è come l'ha fatta"),
    "now.archived": ("It is archived here and not there, or the other way round",
                     "Qui è archiviato e là no, o il contrario"),
    "now.home": ("Its home page is another", "La pagina iniziale è un'altra"),
    "now.changed": ("The date it was last changed is another",
                    "La data dell'ultima modifica è un'altra"),
    "now.position": ("It is in another place among those beside it",
                     "È in un'altra posizione fra quelli che ha accanto"),
    "now.level": ("Its level of confidentiality is not the one that was chosen",
                  "Il livello di riservatezza non è quello scelto"),
    "now.awaited": ("Who will be let in once they have an account is not who could read it in the "
                    "source, or not with what they could do there",
                    "Chi entrerà appena avrà un account non è chi nella fonte poteva leggerlo, o "
                    "non con ciò che là poteva fare"),
    "now.lists": ("A list of pages in it is not as the import made it",
                  "Un elenco di pagine al suo interno non è come l'ha fatto l'importazione"),
    "now.listed": ("A list in it names pages that not all who read it could read in the source",
                   "Un elenco al suo interno nomina pagine che nella fonte non tutti i suoi "
                   "lettori potevano leggere"),
    "now.locked": ("It is locked here and was not left so, or the other way round",
                   "Qui è bloccato e non era stato lasciato così, o il contrario"),
    "now.note": ("The note of the version is another", "La nota della versione è un'altra"),
    "now.name": ("The file has another name", "Il file ha un altro nome"),
    "now.type": ("The file is said to be of another type", "Il file risulta di un altro tipo"),
    "now.thread": ("It is in another discussion, or about another passage",
                   "È in un'altra discussione, o su un altro passaggio"),
    "now.over": ("The discussion is closed here and open there, or the other way round",
                 "La discussione qui è chiusa e là aperta, o il contrario"),
    "now.resolved": ("The discussion was closed at another moment",
                     "La discussione è stata chiusa in un altro momento"),
    "recount.links": ("A link of the source is not there, and the report does not say it",
                      "Manca un collegamento della fonte, e il rapporto non lo dice"),
    "recount.values": ("Values are not those of the source, and the report does not say it",
                       "Ci sono valori diversi dalla fonte e il rapporto non lo dice"),
    "recount.words": ("Words of the source are not there, and the report does not say it",
                      "Mancano parole della fonte, e il rapporto non lo dice"),
    "report.absent": ("In the backup, not in Syna and not in the report",
                      "Nel backup, non in Syna e non nel rapporto"),
    "report.silent": ("In the backup and in Syna, not in the report",
                      "Nel backup e in Syna, non nel rapporto"),
}
# fmt: on


def _pick(words: _Words, language: str) -> str:
    return words[1] if language == "it" else words[0]


def t(key: str, language: str, **values: Any) -> str:
    return _pick(_TEXTS[key], language).format(**values)


def kind_text(kind: str, language: str) -> str:
    return _pick(_KINDS[kind], language) if kind in _KINDS else kind


def code_text(code: str | None, language: str) -> str:
    """Why, in words; the code itself when it has none."""
    if not code:
        return ""
    return _pick(_CODES[code], language) if code in _CODES else code


def has_words(code: str) -> bool:
    return code in _CODES


# What a reader says of an element that has an outcome of its own: told there, not twice.
_TOLD = frozenset(
    (
        "attachment.missing",
        "attachment.none_given",
        "body.missing",
        "restriction.unknown_holder",
        "automation.rule",
        "script.workflow",
        "script.settings",
        # One for each page: ``space.parents_missing`` counts them.
        "page.parent_missing",
    )
)


# What a product keeps for its own work: nobody wrote it and nobody can do anything about it, so
# a page for people counts it in one line. The JSON has each.
OF_THE_PRODUCT = frozenset(
    ("person.attribute", "group.attribute", "group.role", "settings", "system", "property",
     "relation", "permission.off", "label.system", "table.internal", "workflow.built_in")
)  # fmt: skip


def not_checked(language: str) -> str:
    """What a parity document does not look at, in a line."""
    return t("not_checked", language)


def whose_rule(language: str) -> str:
    """What the count of who reads rests on."""
    return t("whose_rule", language)


def other_edition(language: str) -> str:
    """What a document does not tell, of an import made by a Syna that worked in another way."""
    return t("other_edition", language)


def left_out(lost: Iterable[Lost]) -> list[dict[str, Any]]:
    """What the reader of a backup did not carry, by its code, the most first."""
    counts: Counter[tuple[str, str]] = Counter()
    for one in lost:
        # Said once for a space, of all the pages it is about.
        count = one.detail.get("pages" if one.code == "space.parents_missing" else "count")
        counts[one.severity, one.code] += count if isinstance(count, int) else 1
    return [
        {"code": code, "state": severity, "count": count}
        for (severity, code), count in counts.most_common()
        if code not in _TOLD
    ]


__all__ = [
    "code_text",
    "has_words",
    "kind_text",
    "left_out",
    "not_checked",
    "other_edition",
    "t",
    "whose_rule",
]
