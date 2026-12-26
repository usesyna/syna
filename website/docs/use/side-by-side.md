---
title: Side by side
nav: Side by side
description: Keep two things open at once, each in its own half of the window.
---

On a wide window you can keep two things open at once: notes beside a conversation, a row beside its database, two pages to compare. Each half is the whole of Syna without the sidebar, with its own top bar, search and history.

## Open something beside

- Hold **Option** on a Mac, or **Alt** elsewhere, and click a link: in the sidebar, in a page, in a message, or a row of a database.
- Or choose **Open beside** in the menu of a page, a whiteboard, a row or a conversation. In the command palette, **Open beside** puts there what you are looking at.

The next thing you open beside takes the place of the one that is there. The same click made in the half beside opens in the first one. Links in the sidebar always open in the first half.

## Work with the two halves

- Drag the line between them to change their width, or reach it with Tab and use the arrow keys. A double click makes them equal.
- **Swap the halves** changes their sides.
- **Close this half** gives the whole window to the other one, which stays as it is: what you were writing, and its undo, are still there.
- **F6** moves the keyboard to the other half, to the place where you left it. On most laptops it is Fn and F6. The command palette has all of these too.

Each half has its own undo: undoing in one never touches the other. Closing a half waits for what you wrote to be saved, and asks you first if the server cannot be reached.

The two halves come back when you reload the tab, on the same pages. A new tab starts with one.

## Small windows and phones

Under about 1100 pixels there is room for one half only, and the first one shows. The other is kept as it is and comes back when the window is wide again. On phones there is no second half.

While there are two halves, the preview of a row opens in the middle instead of at the side, and threads open over the conversation.

## If it stays empty

The half beside is a frame that Syna opens on its own address. If you run Syna behind a proxy that sends `X-Frame-Options: DENY`, or its own `frame-ancestors` policy, let it allow the same address (`SAMEORIGIN`, or `'self'`). Until then the half beside says it did not open and offers the page in the whole window.
