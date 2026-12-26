---
title: Your account
nav: Your account
description: Your name and photo, your meeting link, two-step verification, passkeys and the browsers signed in to your account.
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

### Where you're signed in

**Where you are signed in** lists the browsers signed in to your account, with when each session started and when it ends. A session opened with a passkey says "with the fingerprint". **Sign out** ends one, and **Sign out of all the others** ends every session but this one.
