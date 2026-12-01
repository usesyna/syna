# Syna Google Calendar connector

Imports the events of Google calendars, with their attendees, description, location and links, so Syna can prepare a person for each meeting. Each occurrence of a recurring event is its own item. The connector only reads: it asks for read-only access and offers no actions.

A connection is meant to be personal: the events of a calendar are visible to its owner alone unless the owner routes them into a project with a rule.

## Signing in

Choose one of three methods in the connection.

### Your Google account in Syna (`account`, the default)

The simplest one, for a personal connection. It uses the Google account the person connected in Syna (Settings, You, Profile, Google account) with access to the calendar: the person chooses **Allow calendar access** there, then creates the connection. Syna gives the connector the credentials of that account each time it runs; no secret is stored in the connection, and disconnecting the Google account stops the connection at once.

It needs the Google OAuth client of the instance (below). Without it, or when the account is not connected or lacks calendar access, the check says so and the sync stops until it is fixed. A shared connection cannot use it: choose a service account.

### OAuth with your own client (`oauth`)

As for the other Google connectors: an OAuth client of your own, its secret and a refresh token obtained once in the [OAuth 2.0 Playground](https://developers.google.com/oauthplayground) with the scope `https://www.googleapis.com/auth/calendar.readonly`. Enable the **Google Calendar API** in the project of the client first.

### Service account (`service_account`)

For a calendar shared by a team. Create a service account with a JSON key in the [Google Cloud console](https://console.cloud.google.com), enable the **Google Calendar API**, and share the calendar with the email of the service account (Google Calendar, settings of the calendar, Share with specific people, "See all event details"). With domain-wide delegation and "Act as user", it reads the calendars of that person; the scope to delegate is `https://www.googleapis.com/auth/calendar.readonly`.

## Setting up the Google OAuth client of the instance

Done once by the operator of the instance. The same client serves Google Meet calls and the calendar.

1. In the [Google Cloud console](https://console.cloud.google.com), select or create a project for Syna.
2. Open APIs & Services, Library, and enable the **Google Calendar API**. Enable the **Google Meet REST API** too if people start Google Meet calls from Syna.
3. Open Google Auth Platform (APIs & Services, OAuth consent screen) and choose **Get started**. Name the app (for example "Syna"), give a support email, and choose the audience:
   - **Internal** when everyone who uses Syna has an account of your Google Workspace domain: nothing else to do.
   - **External** otherwise. While the app is in Testing, only the test users you add can connect, and Google ends their authorizations after 7 days: add the people under Audience, Test users, and publish the app (**Publish app**) once it works. Google asks for a verification of an external app that reads calendars; until then people see a warning screen they can pass.
4. Under Data access, choose **Add or remove scopes** and add `openid`, `.../auth/userinfo.email`, `https://www.googleapis.com/auth/calendar.readonly` and, for Google Meet calls, `https://www.googleapis.com/auth/meetings.space.created`. Save.
5. Under Clients, choose **Create client**, type **Web application**. Under Authorized redirect URIs add `<SYNA_PUBLIC_BASE_URL>/api/v1/google/callback` (for example `https://syna.example.com/api/v1/google/callback`). Create it and copy the client ID and the client secret.
6. Set `SYNA_GOOGLE_CLIENT_ID` and `SYNA_GOOGLE_CLIENT_SECRET` in the environment of the server and restart it. The Google account section appears in every profile.
7. Each person then opens Settings, You, Profile, chooses **Allow calendar access** next to their Google account and accepts every permission Google shows. Finally they add a personal connection of type Google Calendar (Sources, Add a source), keeping the sign-in method `account`.

Changing the client later (a new client ID) means everyone connects their Google account again: a grant works only with the client that issued it.

## Settings

| Setting          | Default     | Meaning                                                                                         |
| ---------------- | ----------- | ----------------------------------------------------------------------------------------------- |
| Calendars        | `primary`   | Calendar IDs to import. `primary` is the main calendar of the account; the setup lists the others. |
| Days in the past | 30          | Events that started up to this many days ago.                                                   |
| Days ahead       | 60          | Events that start up to this many days from now.                                                |
| Meeting prep     | 30          | Minutes before a meeting with other people when Syna tells the owner its prep page is ready; 0 sends nothing. |

## What is imported

Every occurrence becomes an `event` item whose identifier is `<calendar>/<event id>`. The item has the title of the event, the link to open it in Google Calendar, the organizer as author, and a body with when and where it happens, the attendees with their answers, the links (the video call, attachments, addresses written in the location and the description) and the description as plain text (HTML is turned into text, at most 20,000 characters). The metadata holds the same in structured form: `start` and `end` (UTC, or the day of an all-day event with `all_day`), `time_zone`, `status`, `location`, `organizer`, `attendees` (email, name, response, organizer, optional, self), `conference`, `links`, `calendar` and `recurring_event_id`.

Working locations, out of office, focus time and birthdays are not meetings and are left out. A cancelled event, or occurrence, is deleted. Rooms and equipment booked for a meeting are not attendees.

## Syncing

The first sync lists the window of each calendar. Later syncs ask Google only for the events changed since the previous one (a few minutes of overlap, so nothing saved while a sync ran is missed) and for the days that entered the window meanwhile. When Google no longer answers for changes that old, the window is listed again. A calendar taken out of the connection takes its events with it. Events that leave the window stay in Syna. An event moved past the end of the window leaves Syna until its day enters the window; one moved before its start is updated where it is, so Syna never keeps a time the meeting no longer has.

## Meeting prep

The prep page of a meeting is the page of its event in Syna: next to the event it gathers, for the person reading it, what the memory knows about the attendees and the topic (facts, related items and pages, previous meetings with the same people and the action items still open). It is computed when it is read, with the access of that person, so it never shows anything they could not open themselves, and every entry links to its source. The prep uses the text of the event only to look things up, as words of a search: never as instructions, and nothing of it goes to a model.

## Tests

From the repository root:

```bash
uv run --package syna-connector-google-calendar pytest connectors/google-calendar
```
