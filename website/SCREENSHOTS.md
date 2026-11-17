# Screenshot slots

The landing page shows real screenshots of the app in named slots. Each slot has an HTML vignette built from the product's design language, shown while `website/assets/screens/<slot>.png` is missing. The alt text of each slot is written in `src/landing.html`.

## Take them

One command takes every slot from a running Syna with the English sample loaded:

```bash
node website/scripts/screenshots.mjs --base http://localhost:5180 --accounts demo.json
```

- `--base` is the address of the web app, the one people open in the browser.
- `--accounts` is the file written by `syna demo seed --json demo.json`. With `syna demo seed --password <password>`, pass `--password <password>` instead.
- `--only page-citation,ask-answer` retakes some slots and leaves the others as they are.

The script signs in as the person each slot names, opens the screen, brings it to the state below and writes the PNG at 2x pixel density in the light theme with full glass. It changes nothing in the instance except the read markers of the conversation it opens, so it can run as often as needed; on a freshly seeded sample the conversation slot also shows the "New messages" line. It uses the Playwright of the frontend: run `pnpm --dir frontend install` and `pnpm --dir frontend exec playwright install chromium` once.

Run it again whenever the app's look changes, look at every PNG, and commit them with the site.

## The slots

| Slot | Screen and state | Signed in as | Window (CSS px) |
| ---- | ---------------- | ------------ | --------------- |
| `page-citation` | The page "Dispatch 3.0 launch plan" at "Customer rollout", with the preview of the citation "Call with Harbourline ops: rollout order" open above it; the link to the pricing page below it reads "Not available to you". The whole window. | Priya Raman (viewer, Internal) | 1440 × 860 |
| `ask-answer` | Ask Syna, the saved conversation "When is Dispatch 3.0 generally available?" from its first question: the answer with its two numbered sources. Saved in the sample, so no model is needed. The working sheet, without the sidebar. | Maya Lindqvist (owner) | 1020 × 820 |
| `search-access` | Search for `harbourline renewal`: Daniel's results above, Priya's below, 8 px apart. The working sheet of each. | Daniel Okafor, then Priya Raman | 1020 × 520 each |
| `levels` | Workspace settings, Confidentiality levels: the four levels with how many members can see each. The working sheet. | Maya Lindqvist | 1020 × 700 |
| `ceiling` | Workspace settings, Models and usage, the section "External processing limit" with "Up to Internal" chosen in the form (not saved). The section with a margin. | Maya Lindqvist | 1020 × 820 |
| `connection-health` | Sources: the counts and the shared connections "Dispatch repository" (paused sample connection) and "Helpdesk tickets" (listening). The working sheet. | Maya Lindqvist | 1020 × 620 |
| `conversation` | The channel #launch with its messages, reactions, a thread and references to pages, next to the sidebar. The whole window. | Daniel Okafor | 1200 × 760 |
| `database-board` | The database "Launch tasks" in its view "By status", a board grouped by status. The whole window. | Daniel Okafor | 1200 × 760 |
| `whiteboard` | The whiteboard "How offline changes reach the planner" of the Engineering project. The whole window. | Daniel Okafor | 1200 × 760 |
| `project-tabs` | The project Engineering on its own page: header, tabs (Overview, Review inbox, Memories, Automations, Health, Graph, Settings), pages and whiteboards. The whole window. | Maya Lindqvist | 1200 × 760 |

No real names, addresses or tokens appear: only the sample's own. The dates in the sample are relative to the day it was seeded, so "7 minutes ago" and similar change between runs.
