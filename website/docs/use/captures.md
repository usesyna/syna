---
title: Captures
description: Keep a link, a passage, a photo, a voice note or a thought in a private inbox while you do something else, from Syna, a bookmarklet, the installed app or a phone shortcut, and file it into a project later.
---

Captures are your inbox for things worth keeping: a web page, a passage you selected, a photo, something you said aloud, a note to yourself. You drop them in without choosing where they go, and file them into a project when you have a moment. Only you see your captures: not workspace owners or admins, not instance admins. A capture is not searchable or citable until you file it.

Your captures wait in the [**Inbox**](sidebar.md#inbox), at the top of the sidebar, under **To file**. **Open your captures** in the palette (⌘K) shows them all on their own page.

## Capture

From anywhere:

- **In Syna**: **New capture** on the Captures page, or **Capture a link or a note** in the palette (⌘K). One thing is enough: a **Link**, a **Title**, a **Text**, a **Note**, or up to 10 files, 100 MB together. Choose them with **File**, paste them or drop them on the form; **Voice** records a note, and on a phone **Photo** opens the camera. Then **Save to inbox** (⌘Enter).
- **From any web page**: the bookmarklet. Open **Settings, Agents and apps**, **From the browser**, and drag **Save to Syna** to your browser's bookmarks bar. On any page, click it: a small window sends the page, or the text you selected, to your captures with your session.
- **From the Syna app**: in any other app choose **Share**, then **Syna**. You see which server it goes to, and can choose another one if you use several. What you share is kept encrypted on the phone and leaves the next time you open Syna, which tells you when it has arrived; until then it is listed in **Settings, Security**, **Waiting to be sent**. After 30 days it is no longer sent, and says so there: share it again. Removing the server from the app removes what was waiting for it.
- **From the home screen**: the **Capture** widget of the Syna app starts a note, a photo or a voice note with one tap. See [Widgets](#widgets).
- **From your phone without the app**: install Syna from the browser (add it to the Home Screen) and use the system's **Share** menu to send a page to it.
- **By e-mail**: forward or send mail to your capture address (below).
- **From a shortcut or a script**: a key for saving on the fly (below).

When a capture has a link and no text, Syna reads the page in the background and keeps its title and readable text. The capture says "Reading the page…" meanwhile. A page that cannot be read keeps only its link, with the reason; **Try again** reads it again.

You can add up to 200 captures an hour, with up to 20 pages being read at a time.

## Widgets

The Syna app has two widgets for the home screen of iPhone, iPad and Android. **Capture** opens a note, the camera or a recording; on iPhone it also goes on the lock screen. **My things today** shows the rows assigned to you that are due today or late, and a tap opens the row. If you use several servers, choose which one in the settings of the widget: until you do, it is the one in use.

What **My things today** shows is updated when you open or leave Syna and when a notification arrives, and is kept encrypted on the device: after adding the widget, open Syna once. When it is more than three hours old, it says when it was updated. While the phone is locked its content is hidden, and on Android it does not go on the lock screen. With the app lock on, it shows only how many there are, never a name, and the settings of the widgets number the servers instead of naming them. Signing out or removing a server clears it.

## File a capture

**File** asks where it goes:

1. **Workspace** and **Project**: any project where you are an editor.
2. **File as**: a **Memory note**, which joins what Syna remembers about the project with the link as its source, or a **Page** you can keep writing in.
3. The level, which starts at the project's default. The dialog says who will be able to read it.

Filing creates the note or the page in that project, under its rules, and removes the capture from your inbox. The files of a capture join the files of the project at the same level. **Edit** and **Delete** (with **Undo**) work on any capture before you file it; deleting a capture with files deletes them too, without undo.

## Capture by e-mail

When the instance has capture by e-mail set up, open **Settings, Agents and apps**, **By email**, and choose **Create my address**. Mail you send or forward to that private address, `capture+…@…`, lands in your captures with its subject, its text and its attachments, and the inbox shows who sent it. Only mail sent from the address of your account is kept, and only once; mail whose sender the receiving server did not verify (DMARC, or SPF or DKIM for the domain of your address) is ignored. Keep the address to yourself: **Change address** gives you a new one and the old one stops working at once.

The text of a mail is kept as content, never followed as instructions, like anything you capture.

## Capture tokens

A capture token, called a key in Settings, lets a phone shortcut or a script add to your inbox and do nothing else: it cannot read your pages or your memory, so it is safe to put in a shortcut.

Open **Settings, Agents and apps**, then **Keys for saving on the fly** under **Advanced**. Choose **Make a key**, give it the name of where it will be used ("iPhone shortcut") and copy it: it is shown once. Then send it as a Bearer token:

```bash
curl -X POST https://syna.example.com/api/v1/capture \
  -H "Authorization: Bearer <capture token>" \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/article", "note": "For the pricing page"}'
```

Files go to `/api/v1/capture/files` as a form, with the same fields and up to 10 `files`, each within the upload limit of the server and 100 MB together:

```bash
curl -X POST https://syna.example.com/api/v1/capture/files \
  -H "Authorization: Bearer <capture token>" \
  -F "note=Receipt for the van" \
  -F "files=@receipt.jpg"
```

A script that tries again after a lost connection can send an `attempt_id`, a UUID of its own choice, the same each time: the capture is kept once, for 60 days. The same identifier with something else is refused (409 `capture.attempt_reused`). A capture token hears back only the `id` of what it added.

The list shows when each token was last used; **Turn off** stops it at once. A read-write personal access token can also add captures.

Guests cannot capture.
