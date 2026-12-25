---
title: Google Calendar connector
nav: Google Calendar
description: Import the events of Google calendars with their attendees and links, so Syna can prepare a person for each meeting. Read only.
---

The Google Calendar connector imports the events of Google calendars, with their attendees, description, location and links, so Syna can prepare a person for each meeting. Each occurrence of a recurring event is its own item. The connector only reads: it asks for read-only access and offers no actions. For the setup steps and rules shared by all connections, see the [overview](index.md).

A connection is meant to be personal. By default the events of a calendar are visible to its owner alone. If the owner turns that privacy off, or the connection is shared, new events follow the project and level of the connection, or the destination of a routing rule that matches them, so choose them with care. Events already imported stay private to the owner. See [shared and personal connections](index.md#shared-and-personal-connections).

## What it needs

Choose one of three sign-in methods in the connection (Sign-in method, `auth`).

### Your Google account in Syna (`account`, the default)

The simplest method, for a personal connection. It uses the Google account you connected in Syna, with access to the calendar:

1. Open **Settings, Profile and appearance**, then **Google account** under **Advanced**. If no Google account is connected, choose **Connect with calendar access**. If one is already connected without calendar access, choose **Allow calendar access**. Accept every permission Google shows. Connecting also asks for the permission to create Google Meet meetings, which is used for calls, not for the calendar.
2. Add a personal connection of type Google Calendar and keep the sign-in method `account`.

Syna hands the connector the credentials of that account each time it runs. No secret is stored in the connection, and disconnecting the Google account stops the connection at once. This method needs the Google OAuth client of the instance (below). Without it, or when the account is not connected or lacks calendar access, the check says so and the sync stops until it is fixed. A shared connection cannot use this method: choose a service account.

### OAuth with your own client (`oauth`)

Create an OAuth client of your own, as for the other Google connectors, of type Web application, with `https://developers.google.com/oauthplayground` as an authorized redirect URI. Enable the **Google Calendar API** in the project of the client. Then get a refresh token once in the [OAuth 2.0 Playground](https://developers.google.com/oauthplayground): choose the settings gear, tick **Use your own OAuth credentials** and enter your client ID and secret, authorize the scope `https://www.googleapis.com/auth/calendar.readonly`, and exchange the code for tokens. In the connection, fill the OAuth client ID (`client_id`), the client secret (`client_secret`) and the refresh token (`refresh_token`).

### Service account (`service_account`)

For a calendar shared by a team:

1. In the [Google Cloud console](https://console.cloud.google.com), create a service account with a JSON key and enable the **Google Calendar API**.
2. Share the calendar with the email of the service account: in Google Calendar, open the settings of the calendar, choose Share with specific people, and give it "See all event details".
3. Paste the whole key file in the connection (`service_account_json`).
4. Set Calendars (`calendars`) to the ID of the shared calendar. The default, `primary`, is the calendar of the service account itself, not the one you shared.

With domain-wide delegation and Act as user (`impersonate`), the service account reads the calendars of that person. The scope to delegate is `https://www.googleapis.com/auth/calendar.readonly`.

### The Google OAuth client of the instance

The `account` method needs a Google OAuth client, set up once by the person who runs Syna. The same client serves Google Meet calls and the calendar.

1. In the Google Cloud console, select or create a project for Syna.
2. Open APIs & Services, Library, and enable the **Google Calendar API**. Enable the **Google Meet REST API** too if people start Google Meet calls from Syna.
3. Open Google Auth Platform (APIs & Services, OAuth consent screen) and choose **Get started**. Name the app, give a support email and choose the audience. Choose **Internal** when everyone who uses Syna has an account of your Google Workspace domain. Choose **External** otherwise: while the app is in Testing only the test users you add can connect, and Google ends their authorizations after 7 days, so add the people under Audience, Test users, and publish the app once it works. Google asks to verify an external app that reads calendars. Until then people see a warning screen they can pass.
4. Under Data access, choose **Add or remove scopes** and add `openid`, `.../auth/userinfo.email`, `https://www.googleapis.com/auth/calendar.readonly` and, for Google Meet calls, `https://www.googleapis.com/auth/meetings.space.created`.
5. Under Clients, create a client of type **Web application**. Under Authorized redirect URIs add `<SYNA_PUBLIC_BASE_URL>/api/v1/google/callback`, for example `https://syna.example.com/api/v1/google/callback`. Copy the client ID and the client secret.
6. Set `SYNA_GOOGLE_CLIENT_ID` and `SYNA_GOOGLE_CLIENT_SECRET` in the environment of the server and restart it. **Google account** then appears in everyone's **Profile and appearance**, under **Advanced**.

Changing the client later means everyone connects their Google account again: a grant works only with the client that issued it.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Calendars (`calendars`) | `primary` | Calendar IDs to import. `primary` is the main calendar of the account. The ID of another calendar is in Google Calendar, under the settings of that calendar, Integrate calendar. The setup lists the calendars it can reach. |
| Days in the past (`past_days`) | 30 | Import the events that started up to this many days ago, from 0 to 365. |
| Days ahead (`future_days`) | 60 | Import the events that start up to this many days from now, from 1 to 365. |
| Meeting prep (`prep_minutes`) | 30 | Minutes before a meeting with other people when Syna tells the owner its prep page is ready. 0 sends nothing. The prep page is always there. |

## What is imported

Every occurrence becomes an `event` item with the identifier `<calendar>/<event id>`. It has the title of the event, a link to open it in Google Calendar, the organizer as author, and a body with:

- when and where it happens,
- the attendees with their answers,
- the links: the video call, attachments, and addresses written in the location and the description,
- the description as plain text. HTML is turned into text, at most 20,000 characters.

The metadata holds the same in structured form: `start` and `end` (UTC, or the day of an all-day event with `all_day`), `time_zone`, `status`, `location`, `organizer`, `attendees`, `conference`, `links`, `calendar` and `recurring_event_id`.

Working locations, out of office, focus time and birthdays are not meetings and are left out. Rooms and equipment booked for a meeting are not attendees.

## Meeting prep

The prep page of a meeting is the page of its event in Syna. Next to the event it gathers, for the person reading it, what the memory knows about the attendees and the topic: facts, related items and pages, previous meetings with the same people, and the action items still open. It is computed when it is read, with the access of that person, so it never shows anything they could not open themselves, and every entry links to its source. The text of the event is used only as words of a search to look things up, never as instructions.

## How syncs work

The first sync lists the window of each calendar. Later syncs ask Google only for the events changed since the previous one, with a few minutes of overlap so nothing saved while a sync ran is missed, and for the days that entered the window meanwhile. When Google no longer answers for changes that old, the window is listed again.

## Deletions

A cancelled event or occurrence is deleted. A calendar taken out of the connection takes its events with it. Events that leave the window stay in Syna. An event moved past the end of the window leaves Syna until its day enters the window. One moved before its start is updated where it is, so Syna never keeps a time the meeting no longer has.

## Limits

- Read only. There are no actions.
- No real-time updates: the connector receives no webhooks and imports at the sync interval of the connection.
- Events are imported from the window of days before and after today. An event changed later can still be updated, or moved out of the window, as described under Deletions.
