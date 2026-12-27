---
title: Your account
nav: Your account
description: Your name and photo, your meeting link, two-step verification, passkeys, the browsers signed in to your account and how to delete it.
---

Your account is the same in every workspace of the instance. Open **Settings** from the account menu at the bottom of the sidebar. The pages under **You** are only yours: **Profile and appearance**, **Notifications**, **Security**, and **Agents and apps**. This page covers the first and the third; the others are in [Notifications](notifications.md), [Captures](captures.md) and [the agent server](../develop/agent-server.md).

## Profile and appearance

**Name** is how the people in your workspaces see you. **Email** is the address of your account: only whoever runs Syna can change it.

**Photo** replaces your initials wherever you appear. Choose **Upload a photo** or drop an image on the section, then frame it: drag to move it and zoom with the slider (or pinch on a phone), and **Save photo**. Your browser sends only a small square picture drawn from the part you framed, so nothing else of the file, such as camera details, leaves your device. Syna takes PNG, JPEG or WebP, never SVG or GIF. **Change** and **Remove** do what they say.

Your photo is seen by the people who can see you: the members of the workspaces you share and, if guests are in your conversations, the guests of conversations they can still read. It appears wherever your initials did, and changes there at once; bots and integrations keep their own icons. Exports, public shared pages, e-mails and the agent server never carry it. Removing or replacing it deletes the stored file, and so does the deactivation of your account.

**Your meeting link** is your own meeting room, a Zoom personal room or a Google Meet or Teams link you keep. In a workspace that uses people's own links, **Start a call** posts it. See [Conversations](conversations.md#start-a-call).

**Theme**, **Text size** and **Language** change how Syna looks for you. The theme belongs to this browser, the other two follow your account. **Memories** is what Syna knows about you: only you read it. **Who knows what** appears when one of your workspaces uses it: there you say what colleagues can ask you about, or choose not to be suggested ([more](ask.md#choose-for-yourself)). Under **Advanced** you find your **Google account**, **Transparency**, the **First steps guide**, and the **Colours and font** chosen for the whole server.

## Security

### Two-step verification

Two-step verification asks for a code from an authenticator app after your password. Turn it on in **Code from your phone**, with **Turn on the code**, and keep the backup codes somewhere safe: **Make new ones** replaces them. **Stop asking for it** turns it off. A workspace may require it: see [Two-step verification](../admin/two-step.md).

### Passkeys

A passkey lets you sign in with your fingerprint, your face or the PIN of your device instead of typing your password. Your device keeps the passkey and checks that it is you every time. It is an additional way to sign in to an account that has a password: your password keeps working, and a passkey does not turn two-step verification on. If a workspace requires two-step verification, you still need your authenticator app.

![Settings, Security, Fingerprint or face, with one passkey named Work laptop](/assets/screens/passkeys.png)

- **Add**: open **Fingerprint or face** and choose **Add this computer** (**Add this phone** on a phone), confirm with your password (and a code when two-step verification is on), then follow your browser's prompt and give the passkey a name you will recognise, such as the device it lives on. An account can have up to 20.
- **Sign in**: on the sign-in page, choose **Sign in with a passkey**. It needs neither your password nor a code.
- **Rename** and **Remove**: from the list. Removing one asks for your password again, and a code when two-step verification is on.

Accounts that sign in only with single sign-on are not offered passkeys: set a password first in **Password**. If your device is lost, remove its passkey from another signed-in browser, or ask whoever runs Syna.

### The app on your phone

The Syna app for iPhone, iPad and Android can hold more than one server: **Add another Syna** asks for the address you open it with in the browser, and **Change Syna** moves between them. **Sign out and remove** takes a server off the device and deletes what the app kept of it.

The app signs you in through the browser of the device, and asks you to sign in again 90 days later. It can ask for your face, your finger or the code of the phone before it opens: choose when in **Settings, Security**, **This phone**, on the line **App lock**. The lock is off until you turn it on.

### Where you're signed in

**Where you are signed in** lists the browsers and apps signed in to your account, with when each session started and when it ends. A session opened with a passkey says "with the fingerprint". **Sign out** ends one, and **Sign out of all the others** ends every session but this one.

## Without a connection, in the app

The Syna app for phones shows again what you opened on that device when there is no network: home, conversations, pages and databases. A line at the bottom says that you are offline and how old what you see is. Pages, databases and whiteboards can only be read until the connection is back, and whiteboards need it to open.

You can still write messages and make [captures](captures.md). They are marked as not sent yet and leave by themselves, once, when the server answers. Until then you find them in **Settings, Security**, **Waiting to be sent**, where you can delete them. If the server refuses one, the app tells you why and keeps your text. A file attached to a message needs a connection.

If the network falls while you are typing in a page, the app keeps what had not been saved: when you are back it goes into the page, or the page shows it to you to copy.

What is kept is encrypted and is deleted when you sign out. After 7 days without reaching the server it no longer opens. Your administrator can turn this off: see [Reading offline in the app](../operate/security.md#reading-offline-in-the-app).

## Delete your account

Anyone can delete their own account, at once and without asking an admin: open **Settings, Security** and choose **Delete** on the last line, **Delete my account**. It works the same in the app.

Before you confirm, Syna says what goes and what stays:

- **What goes**: your name, email, photo and password, your access to every workspace, your devices, tokens and passkeys, your drafts and scheduled messages. Your personal workspace goes with everything in it, and so does any other workspace where you are alone.
- **What stays**: what you wrote in the workspaces you shared with others. It is signed "Deleted account" wherever your name was. Your private pages in those workspaces are closed at once and go to the trash after 30 days, as when anyone leaves.

You confirm with your password, and a code when two-step verification is on. If you sign in only through your company, Syna asks you to sign in again when your last sign-in is more than ten minutes old, then brings you back to the same place.

It cannot be undone. The same email can be invited again later, as a new account that has nothing of the old one.

Syna refuses, and says what to do first, when:

- you are the only owner of a workspace that has other people: make someone else an owner in **People and access**, or delete the workspace;
- you are the only instance admin and there are other accounts: make someone else an instance admin;
- one of your workspaces is under a legal hold: ask who manages it.
