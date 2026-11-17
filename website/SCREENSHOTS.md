# Screenshot slots

The landing page shows HTML vignettes built from the product's design language. Each one sits in a named slot. Drop a PNG at `website/assets/screens/<name>.png` and the next build shows the screenshot in place of the vignette, with the alt text already written in `src/landing.html`. Nothing else needs to change.

Common to every slot:

- The sample workspace in English (Larchwood), so the content matches the captions.
- Light theme, glass on (no reduced transparency).
- PNG, 2x pixel density, cropped to the window or panel named below, without the operating system's chrome.
- No real names, addresses or tokens other than the sample's own.

| Slot | Screen and state | Signed in as | Width (CSS px) |
| ---- | ---------------- | ------------ | -------------- |
| `page-citation` | The page "Dispatch 3.0 launch plan", scrolled to "Customer rollout", with the preview of the citation "Call with Harbourline ops: rollout order" open. The link to the pricing page shows as restricted. | Priya Raman (viewer, Internal) | 760 |
| `ask-answer` | Ask Syna in the Larchwood workspace with two turns: "When is Dispatch 3.0 generally available?" answered with its two sources, then a question the workspace does not cover, answered as not covered. | Daniel Okafor | 680 |
| `search-access` | Two search results panels for `harbourline renewal`, side by side, one per person. Two screenshots joined in one image with an 8 px gap. | Daniel Okafor and Priya Raman | 760 |
| `levels` | Workspace settings, Levels, showing the four default levels and their ranks. | Maya Lindqvist (owner) | 760 |
| `ceiling` | Workspace settings, Models, with the external processing ceiling set to Internal. | Maya Lindqvist | 760 |
| `connection-health` | Sources, the list of connections with their health: "Helpdesk tickets" and "Dispatch repository". | Maya Lindqvist | 760 |

The hero slot (`page-citation`) is the one that matters most. Take it last, once the page editor and the citation preview are in their final form.
