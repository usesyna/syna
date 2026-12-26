---
title: Public roadmap
nav: Roadmap
description: What Syna intends to build next, in order, and the limits that exist today. There are no dates.
---

This page lists what the project intends to do after launch, in the order it plans to do it, and what Syna does not do today. These are intentions, not promises, and there are no dates. To follow the work or ask for something, use [GitHub Discussions](https://github.com/usesyna/syna/discussions), or open an [issue](https://github.com/usesyna/syna/issues) on the repository.

## Next

1. **Page sharing with guests.** Today a guest reaches only the conversations they were added to, and no pages. The plan is to let guests open pages that are shared with them. See [Guests](admin/guests.md).
2. **Two-way GitHub sync.** Today GitHub data comes into Syna, and Syna can create issues and add comments in GitHub. Changes made to an imported issue in Syna do not flow back. See the [GitHub connector](connectors/github.md).
3. **Installing custom connectors without rebuilding the image.** Today a third-party connector is added to the backend and the image is rebuilt. The plan is to publish the connector SDK as a package, so a connector can be installed into a running instance. See [Writing a connector](develop/connectors.md#adding-a-third-party-connector-to-your-instance).

## Known limits

- **No custom domains for public sites.** A [public site](use/sites.md) is served under `/s/` on the address of your instance. This is a limit of the design, not a planned item.
- **Guests see conversations only.** They cannot open pages until the first item above is built.
- **The assistant proposes, a person confirms.** In agent mode, Ask Syna never writes by itself.
- **No calls of its own.** A call opens in Jitsi, in your own video room or in Google Meet; Syna carries no audio or video.
