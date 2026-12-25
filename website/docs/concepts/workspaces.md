---
title: Workspaces and projects
description: How an instance is divided into workspaces and projects, and why every piece of content belongs to exactly one project.
---

A Syna instance is one installation: one database, one file store, one set of accounts. Inside it, content is organised in two levels: workspaces and projects.

```
Instance
└── Workspace (company or personal)
    └── Project
        └── Pages, databases, whiteboards, memory, connections' imports
```

## Workspaces

A workspace is a company's space or one person's space.

- **Company workspaces** have members, each with a role and a clearance. They hold the company's projects, levels, connections, rules and settings.
- **Personal workspaces** belong to one person. Every account gets one when it is created, ready to use with nothing to configure. A personal workspace takes no invitations.

A person can belong to several company workspaces and always has their own personal one. Search and Ask Syna can look in one project, one workspace, or every workspace the person belongs to; the access rules apply in each.

Content never moves or gets copied from one workspace to another. Each workspace also has its own confidentiality levels, its own model settings and its own limit on what may be sent to a model provider.

Who may create new company workspaces is an instance setting: everyone, or instance admins only.

## Projects

Every workspace has a default project named "General", and admins add more. All content belongs to exactly one project: pages, databases, whiteboards, memory items, and whatever a connection imports.

A project has:

- a **visibility**: `workspace`, open to every member of the workspace with their workspace role (except people [limited to some projects](access.md#projects)), or `private`, open only to its own members plus the workspace's owners and admins;
- **members** with an optional role of their own, which replaces their workspace role inside that project;
- a **default level**, given to new content that does not say otherwise;
- a **fact review mode**, `auto` or `queue`, which decides whether facts extracted automatically are used at once or wait for a person to approve them.

See [Roles, levels and projects](access.md) for how these combine, and [Projects and levels](../admin/projects-and-levels.md) for managing them.

## The instance admin

The first account created on a fresh instance becomes the instance admin. This is an operator role: it manages accounts, identity providers, instance settings, background jobs and the status page. It gives no access to any workspace's content. An instance admin reads a company's pages only if they are also a member of that workspace, like anyone else. See [Instance administration](../operate/instance-admin.md).
