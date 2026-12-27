# Screenshot slots

These are real screenshots of the app in named slots, saved as `website/assets/screens/<slot>.png`. The documentation embeds some of them (today `passkeys` and `project-sources`), and the build serves them at `/assets/screens/`. The site pages use their own images in `public/img/`.

## Take them

One command takes every slot from a running Syna with the English sample loaded:

```bash
node website/scripts/screenshots.mjs --base http://localhost:5180 --accounts demo.json
```

- `--base` is the address of the web app, the one people open in the browser.
- `--accounts` is the file written by `syna demo seed --json demo.json`. With `syna demo seed --password <password>`, pass `--password <password>` instead.
- `--only page-citation,ask-answer` retakes some slots and leaves the others as they are.

The script signs in as the person each slot names, opens the screen, brings it to the state below and writes the PNG at 2x pixel density in the light theme with full glass. It changes nothing in the instance except the read markers of the conversation it opens, the hidden notice about the missing model provider, and, the first time, one passkey it adds to Maya's account with a virtual authenticator of the browser, so it can run as often as needed; on a freshly seeded sample the conversation slot also shows the "New messages" line. The sidebar and the lists are limited to the sample workspace. It uses the Playwright of the frontend: run `pnpm --dir frontend install` and `pnpm --dir frontend exec playwright install chromium` once.

Run it again whenever the app's look changes, look at every PNG, and commit them with the site.

## The slots

| Slot | Screen and state | Signed in as | Window (CSS px) |
| ---- | ---------------- | ------------ | --------------- |
| `page-citation` | The page "Dispatch 3.0 launch plan" from "Go/no-go criteria", with the preview of the citation "Call with Harbourline ops: rollout order" open above it; the link to the pricing page after it is left out, because Priya cannot open that page. The window is short so that the wide dates table above stays out of view. The whole window. | Priya Raman (viewer, Internal) | 1440 × 500 |
| `ask-answer` | Ask Syna, the saved conversation "When is Dispatch 3.0 generally available?" from its first question: the answer with its two numbered sources. Saved in the sample, so no model is needed; the notice that no model provider is set up is hidden first. The working sheet, without the sidebar. | Maya Lindqvist (owner) | 1020 × 820 |
| `search-access` | Search for `harbourline renewal`: Daniel's results above, Priya's below, 8 px apart. The working sheet of each. | Daniel Okafor, then Priya Raman | 1020 × 548 each |
| `levels` | Settings, People and access, the line "Confidentiality levels" open under Advanced: the four levels with how many members can see each. The working sheet. | Maya Lindqvist | 1020 × 700 |
| `invite` | Settings, People and access, the invite dialog for `marta.villa@demo.example` with only Engineering chosen, not sent. The dialog. Used in the docs. | Maya Lindqvist | 1020 × 1040 |
| `ceiling` | Settings, AI and usage, the line "What AI can read" open, with its choices and what stays out. A choice is saved as it is made, so the slot shows the one the sample has. The line with a margin. | Maya Lindqvist | 1020 × 820 |
| `connection-health` | All projects, the Sources tab: the counts and the shared connections "Dispatch repository" (paused sample connection) and "Helpdesk tickets". The working sheet. | Maya Lindqvist | 1020 × 620 |
| `project-sources` | The Engineering project, its Sources tab: "Dispatch repository" and "Connect a source" in the top bar. The working sheet. Used in the docs. | Maya Lindqvist | 1020 × 560 |
| `passkeys` | Settings, Security, the line "Fingerprint or face" open with one passkey named "Work laptop". The line with a margin. Used in the docs. | Maya Lindqvist | 1020 × 900 |
| `conversation` | The channel #launch with its messages, reactions, a thread and references to pages. The working sheet. | Daniel Okafor | 1180 × 760 |
| `whiteboard` | The whiteboard "How offline changes reach the planner" of the Engineering project. The working sheet. | Daniel Okafor | 1180 × 720 |

No real names, addresses or tokens appear: only the sample's own. The dates in the sample are relative to the day it was seeded, so "7 minutes ago" and similar change between runs.
