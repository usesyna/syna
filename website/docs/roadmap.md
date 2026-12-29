---
title: Public roadmap
nav: Roadmap
description: What Syna intends to build next, in order, and the limits that exist today. There are no dates.
---

This page lists what the project intends to do after launch, in the order it plans to do it, and what Syna does not do today. These are intentions, not promises, and there are no dates. To follow the work or ask for something, use [GitHub Discussions](https://github.com/usesyna/syna/discussions), where you can also vote for the requests of others.

## Next

1. **Events for agents.** Today an agent outside Syna has to ask whether something is new. With [MCP Events](https://modelcontextprotocol.io/extensions/events/overview) it could subscribe, and start working when someone mentions its owner or assigns them a task. See [Agent server](develop/agent-server.md).
2. **Editing for guests.** Today a guest can read the pages shared with them and comment on them, not edit them. See [Guests](admin/guests.md#share-a-page-with-a-guest).
3. **Two-way GitHub sync.** Today GitHub data comes into Syna, and Syna can create issues and add comments in GitHub. Changes made to an imported issue in Syna do not flow back. See the [GitHub connector](connectors/github.md).
4. **Installing custom connectors without rebuilding the image.** Today a third-party connector is added to the backend and the image is rebuilt. The plan is to publish the connector SDK as a package, so a connector can be installed into a running instance. See [Writing a connector](develop/connectors.md#adding-a-third-party-connector-to-your-instance).

## Known limits

- **No custom domains for public sites.** A [public site](use/sites.md) is served under `/s/` on the address of your instance. This is a limit of the design, not a planned item.
- **Guests read, they do not edit.** They open their channels and the single pages shared with them.
- **The assistant proposes, a person confirms.** In agent mode, Ask Syna never writes by itself.
- **No calls of its own.** A call opens in Jitsi, in your own video room or in Google Meet; Syna carries no audio or video.
