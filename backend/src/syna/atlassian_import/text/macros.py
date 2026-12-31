"""The macros of Confluence and of its popular apps, and how each is carried.

The analyser reads this table to say what an import will do before doing it; the converter reads
the same table to do it (``handlers``: the function named by :attr:`Macro.how`). A macro that is
not here keeps its body, when it has one, or becomes a note that names it.

``same``: the reader finds what the macro showed. ``changed``: its content is there in another
form, such as a picture of a diagram, a copy of an included page or a link. ``missing``: Syna
shows a note with the name of the macro (or nothing, for what has no content of its own, such as
a search box): the report always says it.
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Literal

from syna.atlassian_import.model import Text

type Outcome = Literal["same", "changed", "missing"]


@dataclass(frozen=True, slots=True)
class Macro:
    # The handler: see ``handlers``.
    how: str
    outcome: Outcome
    # As people know it, for the notes and the report.
    title: str
    # The app that brings it; None for those of Confluence itself.
    app: str | None = None
    # What the handler needs to know besides.
    options: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Use:
    """A macro met in a text (``macros_in``)."""

    name: str
    # Whether it holds text of its own.
    body: bool
    params: Mapping[str, str] = field(default_factory=dict)


def _all(
    names: str,
    how: str,
    outcome: Outcome,
    title: str,
    app: str | None = None,
    **options: str,
) -> Iterator[tuple[str, Macro]]:
    macro = Macro(how, outcome, title, app, options)
    return ((name, macro) for name in names.split())


# fmt: off
MACROS: dict[str, Macro] = dict([
    # Text and boxes of Confluence.
    *_all("info", "callout", "same", "Info", icon="info", color="blue"),
    *_all("tip", "callout", "same", "Tip", icon="check", color="green"),
    *_all("note", "callout", "same", "Note", tone="warning", icon="alert", color="amber"),
    *_all("warning", "callout", "same", "Warning", tone="warning", icon="alert", color="red"),
    *_all("panel", "callout", "same", "Panel"),
    *_all("code paste-code-macro", "code", "same", "Code Block"),
    *_all("noformat", "code", "same", "No Format"),
    *_all("expand", "expand", "same", "Expand"),
    *_all("quote", "quote", "same", "Quote"),
    *_all("status", "status", "same", "Status"),
    *_all("section", "section", "same", "Section"),
    *_all("column", "column", "same", "Column"),
    *_all("toc", "toc", "same", "Table of Contents"),
    *_all("toc-zone", "toc_zone", "changed", "Table of Contents Zone"),
    *_all("anchor", "anchor", "changed", "Anchor"),
    *_all("excerpt", "excerpt", "same", "Excerpt"),
    *_all("details", "excerpt", "same", "Page Properties"),
    *_all("children", "children", "same", "Children Display"),
    *_all("pagetree", "children", "changed", "Page Tree"),
    *_all("color", "color", "same", "Colour"),
    *_all("center", "align", "same", "Center", align="center"),
    *_all("align", "align", "same", "Align"),
    *_all("strike", "strike", "same", "Strikethrough"),
    *_all("div span indent pre ul ol li legend lozenge", "body", "changed", "Styled Text"),
    *_all("bgcolor highlight", "color", "same", "Background Colour", background="true"),
    *_all("link link-window", "link", "changed", "Link"),
    *_all("htmlcomment comment", "hidden", "missing", "Comment"),
    *_all("style css-stylesheet", "hidden", "missing", "Style"),
    *_all("tasklist dynamictasklist dynamictasklist2", "tasklist", "changed", "Dynamic Task List"),
    # Other pages, people, files.
    *_all("include", "include", "changed", "Include Page"),
    *_all("excerpt-include", "excerpt_include", "changed", "Excerpt Include"),
    *_all("detailssummary", "report", "changed", "Page Properties Report",
          kind="page-properties-report"),
    *_all("contentbylabel", "report", "changed", "Content by Label", kind="content-by-label"),
    *_all("content-report-table", "report", "changed", "Content Report Table",
          kind="content-by-label"),
    *_all("tasks-report-macro", "report", "changed", "Task Report", kind="task-report"),
    *_all("decisionreport", "report", "changed", "Decision Report", kind="decision-report"),
    *_all("blog-posts", "report", "changed", "Blog Posts", kind="blog-posts"),
    *_all("recently-updated recently-updated-dashboard", "report", "changed", "Recently Updated",
          kind="recently-updated"),
    *_all("jira jiraissues", "jira", "changed", "Jira Issues"),
    *_all("jirachart jirareleasenotes jiraportlet jira-timeline", "jira", "missing", "Jira Chart",
          chart="true"),
    *_all("profile profile-picture", "user", "changed", "User Profile"),
    *_all("attachments", "attachments", "changed", "Attachments"),
    *_all("space-attachments", "note", "missing", "Space Attachments"),
    *_all("gallery", "gallery", "changed", "Gallery"),
    *_all("view-file viewfile viewpdf viewdoc viewxls viewppt pdf", "file", "same", "View File"),
    *_all("multimedia video audio", "file", "same", "Multimedia"),
    *_all("widget", "widget", "same", "Widget Connector"),
    *_all("iframe html-include embed youtube vimeo loom figma-for-confluence sharelinks-urlmacro "
          "googledocs-document googledocs-spreadsheet googledocs-presentation google-drive-docs "
          "miro-macro-resizing", "widget", "changed", "Web Page"),
    *_all("roadmap", "roadmap", "changed", "Roadmap Planner"),
    *_all("chart", "chart", "changed", "Chart"),
    *_all("html", "html", "changed", "HTML"),
    *_all("img", "image", "same", "Image"),
    *_all("create-from-template create-page create-space-button", "button", "missing",
          "Create from Template"),
    *_all("unmigrated-wiki-markup unmigrated-inline-wiki-markup wiki", "wiki", "same",
          "Wiki Markup"),
    *_all("loremipsum cheese", "quiet", "missing", "Sample Text"),
    # What finds or lists things: Syna has its own place for each.
    *_all("livesearch search search-field pagetreesearch", "quiet", "missing", "Search"),
    *_all("listlabels popular-labels related-labels relatedlabels labels-list recently-used-labels "
          "navmap", "quiet", "missing", "Labels"),
    *_all("contributors contributors-summary change-history index space-details spacelogo "
          "spaces spaces-list spacegraph userlister network favpages gadget rss "
          "global-reports junitreport im office-connector content-by-user recently-viewed "
          "report-table spacejump status-list team-calendar calendar questions-listing "
          "ideas-listing create-meeting-note",
          "note", "missing", "List"),
    *_all("redirect viewport-redirect viewport-url-redirect", "redirect", "changed", "Redirect"),
    # Formulas.
    *_all("mathblock mathjax-block-macro easy-math-block eazy-math-block latex latexmath "
          "latex-formatting math mathdisplay mathjax-block orah-latex-block",
          "math", "same", "Formula", "LaTeX Math"),
    *_all("mathinline mathjax-inline-macro easy-math-inline eazy-math-inline latex-inline "
          "mathjax-inline unit", "math_inline", "changed", "Inline Formula", "LaTeX Math"),
    *_all("mathblock-ref", "note", "missing", "Formula Reference", "LaTeX Math"),
    # Diagrams that keep a picture among the files of the page.
    *_all("drawio drawio-sketch inc-drawio inc-drawio-sketch drawio-board", "diagram", "changed",
          "draw.io Diagram", "draw.io"),
    *_all("gliffy gliffy-diagram", "diagram", "changed", "Gliffy Diagram", "Gliffy"),
    *_all("mockup balsamiq balsamiq-mockup bmmockup", "diagram", "changed", "Balsamiq Wireframe",
          "Balsamiq"),
    *_all("mxgraph webwhiteboard yworks-diagram", "diagram", "changed", "Diagram"),
    *_all("lucidchart lucidchart-macro lucidchart-viewer lucidspark", "diagram", "missing",
          "Lucidchart Diagram", "Lucidchart"),
    # Diagrams written as text: Syna shows the text.
    *_all("plantuml plantumlrender plantuml-macro", "source", "changed", "PlantUML Diagram",
          "PlantUML", language="plantuml"),
    *_all("mermaid mermaid-macro mermaid-cloud mermaid-chart mermaiddiagram", "source", "changed",
          "Mermaid Diagram", "Mermaid", language="mermaid"),
    *_all("graphviz digraph flowchart spacegraph-dot", "source", "changed", "Graphviz Diagram",
          "Graphviz", language="dot"),
    *_all("json", "source", "changed", "JSON", language="json"),
    *_all("sql sql-query run beanshell groovy", "source", "changed", "Script or Query",
          "Bob Swift", language="sql"),
    *_all("swagger-open-api swagger-integration open-api openapi", "source", "changed",
          "OpenAPI", language="yaml"),
    # Tables.
    *_all("table-filter table-joiner pivot-table table-transformer table-spreadsheet "
          "table-transformer-macro", "body", "changed", "Table Filter",
          "Table Filter and Charts"),
    *_all("table-chart chart-from-table", "body", "changed", "Chart from Table",
          "Table Filter and Charts"),
    *_all("table-excerpt", "excerpt", "same", "Table Excerpt", "Table Filter and Charts"),
    *_all("table-excerpt-include", "excerpt_include", "changed", "Table Excerpt Include",
          "Table Filter and Charts"),
    *_all("table-plus table-enhancer tableenhancer advanced-tables advanced-table "
          "table-plus-macro", "body", "changed", "Advanced Table", "Advanced Tables"),
    *_all("csv", "csv", "changed", "CSV Table", "Advanced Tables"),
    *_all("excel excel-plugin xlsx office-excel", "file", "changed", "Excel", "Excellentable"),
    *_all("json-table xml-table sql-table", "source", "changed", "Data Table", "Advanced Tables",
          language="json"),
    # Tabs.
    *_all("navitabs ui-tabs rw-tabs rw-ui-tabs-macro deck localtabgroup aura-tab-group "
          "horizontal-nav-group auitabs auihorizontalnav tabs-container", "tabs", "same", "Tabs",
          "Navitabs"),
    *_all("navitab ui-tab rw-tab rw-ui-tab-macro card localtab aura-tab horizontal-nav-item "
          "auitabspage auihorizontalnavpage tab tabs-page", "tab", "same", "Tab", "Navitabs"),
    # Refined.
    *_all("ui-expand rw-ui-expand-macro aura-accordion auiexpander", "expand", "same", "Expand",
          "Refined"),
    *_all("ui-expands rw-ui-expands-macro ui-steps rw-ui-steps-macro ui-group rw-ui-group-macro "
          "rw-ui-progress-tracker-macro", "body", "changed", "Group", "Refined"),
    *_all("ui-step rw-ui-step-macro", "step", "changed", "Step", "Refined"),
    *_all("ui-text-box rw-ui-textbox-macro ui-textbox rw-ui-box-macro rw-ui-panel-macro",
          "callout", "same", "Text Box", "Refined"),
    *_all("ui-button rw-ui-button-macro", "button", "changed", "Button", "Refined"),
    *_all("ui-children ui-children-cards rw-pagetree rw-ui-children-macro", "children", "changed",
          "Children", "Refined"),
    *_all("ui-image rw-ui-image-macro", "body", "changed", "Image", "Refined"),
    *_all("ui-user ui-rss rw-search rw-ui-search-macro", "quiet", "missing", "Refined Theme",
          "Refined"),
    # Aura, AUI and the like.
    *_all("aura-panel aura-background-content aura-card auimessage alert divbox aura-html",
          "callout", "same", "Panel", "Aura"),
    *_all("aura-cards aura-title aura-pretty-link", "body", "changed", "Aura", "Aura"),
    *_all("aura-button auibutton auibuttongroup handy-button clickable", "button", "changed",
          "Button", "Aura"),
    *_all("aura-divider auihorizontalrule", "divider", "same", "Divider", "Aura"),
    *_all("aura-status aura-lozenge auilozenge auibadge", "status", "same", "Status", "Aura"),
    *_all("auiprogresstracker progress-bar progressbar", "note", "missing", "Progress", "Aura"),
    # Handy Macros.
    *_all("handy-status status-handy handystatus handy-status-macro", "status", "changed",
          "Handy Status", "Handy Macros"),
    *_all("handy-date handydate date-handy handy-timestamp", "date", "same", "Handy Date",
          "Handy Macros"),
    *_all("handy-reactions handyreactions handy-poll handy-carousel handy-slider", "note",
          "missing", "Handy Reactions", "Handy Macros"),
    *_all("handy-heading", "body", "changed", "Handy Heading", "Handy Macros"),
    # Excerpts by name.
    *_all("multiexcerpt multiexcerpt-macro multiexcerpt-fast-block-macro "
          "multiexcerpt-fast-inline-macro", "excerpt", "same", "MultiExcerpt", "MultiExcerpt"),
    *_all("multiexcerpt-include multiexcerpt-include-macro "
          "multiexcerpt-include-fast-block-macro multiexcerpt-include-fast-inline-macro",
          "excerpt_include", "changed", "MultiExcerpt Include", "MultiExcerpt"),
    # Scroll exporters and Scroll Versions.
    *_all("scroll-pagebreak scroll-indexterm scroll-bookmark scroll-tablelayout "
          "scroll-exportbutton scroll-pagetitle scroll-content-reference", "hidden", "same",
          "Scroll Export", "Scroll Exporter"),
    *_all("scroll-ignore scroll-ignore-inline scroll-pdf-ignore scroll-pdf-ignore-inline "
          "scroll-content-block scroll-landscape scroll-portrait scroll-title "
          "conditionalcontent sv-translation contenttranslation variant", "body", "same",
          "Scroll Content", "Scroll Exporter"),
    *_all("scroll-only scroll-only-inline scroll-pdf-only scroll-pdf-only-inline", "aside",
          "changed", "Scroll Only", "Scroll Exporter"),
    # Headings.
    *_all("numberedheadings numbered-headings", "body", "changed", "Numbered Headings",
          "Numbered Headings"),
    *_all("easy-heading-free easy-heading-macro easy-heading easyheading", "quiet", "missing",
          "Easy Heading", "Easy Heading"),
    # Approvals and forms: they work on data of their own, which is not in the page.
    *_all("workflow workflow-report pageapproval pageapprovals approvals approval pageactivity "
          "pagestatus pagestates page-activity document-states document-approval "
          "document-management workflowreport statereport documentactivity", "note", "missing",
          "Page Approval", "Comala"),
    *_all("cform cforms form form-field forms-for-confluence confiform confiforms "
          "confiform-table confiform-field confiform-entry-register confiform-list "
          "confiform-card confiform-ifttt survey vote poll", "form", "missing", "Form", "Forms"),
    *_all("excellentable", "note", "missing", "Excellentable", "Excellentable"),
    *_all("timeline", "note", "missing", "Timeline"),
    # What only some of the readers of a page saw: Syna has one public for a page, so nobody
    # reads it here, and the note says so.
    *_all("show-if hide-if show-to hide-from private secret visibility-show-if", "condition",
          "missing", "Visibility", "Visibility"),
    # Text in other languages.
    *_all("markdown markdown-from-url github-markdown markdown-macro", "markdown", "same",
          "Markdown", "Markdown"),
    *_all("github-file git-file bitbucket-file", "source", "missing", "File of a Repository"),
    *_all("footnote cfm-footnote", "footnote", "changed", "Footnote"),
    *_all("display-footnotes", "hidden", "changed", "Footnotes"),
    *_all("tooltip cfm-tooltip", "footnote", "changed", "Tooltip"),
    # Each shows its body to who reads in that language: here they are one after the other.
    *_all("english english-us canadian-en french canadian-fr german italian spanish portuguese "
          "portuguese-br dutch polish turkish czech slovak slovenian croatian hungarian romanian "
          "bulgarian greek danish norwegian norwegian-nb swedish finnish estonian latvian "
          "lithuanian russian ukrainian belarusian chinese japanese korean vietnamese thai hindi "
          "maltese icelandic irish welsh catalan", "body", "changed", "Language",
          "Language Macros"),
])
# fmt: on


def known(name: str) -> Macro | None:
    return MACROS.get(name.strip().lower())


# Words in the name of a macro nobody here knows that say it hid its body from some.
_GUARDS = re.compile(
    r"secret|secure|passw|private|protect|restrict|confidential|encrypt|vault|visib|permission"
    r"|audience|\bhid(?:e|den)\b|only[-_ ]?for\b"
    r"|(?:show|hide|view)[-_ ]?(?:if|to|for|from|users?|groups?)\b"
    r"|\bif[-_ ]?(?:user|group|member|admin|anonymous|logged)"
    r"|(?:user|group|member|admin|staff|internal)s?[-_ ]?only\b"
)


def guards(name: str) -> bool:
    """Whether an unknown macro may have shown its body only to some of the readers of the page:
    then it is treated as those that are known to."""
    return known(name) is None and _GUARDS.search(name.strip().lower()) is not None


def hides(name: str) -> bool:
    """Whether the body of a macro never comes, because only some may have read it. Both readers
    (``markup``, ``wiki``) skip it, so nothing after them can show it by mistake."""
    macro = known(name)
    return guards(name) if macro is None else macro.how == "condition"


def macros_in(text: Text) -> Iterator[Use]:
    """The macros of a text in order, those inside others after what holds them, without
    converting it."""
    from syna.atlassian_import.text import wiki
    from syna.atlassian_import.text.handlers import read_call
    from syna.atlassian_import.text.markup import clean, parse

    if text.format == "plain":
        return
    trees = [wiki.parse(text.text) if text.format == "wiki" else parse(clean(text.text))]
    while trees:
        for node in trees.pop().walk():
            if node.tag not in ("ac:structured-macro", "ac:macro"):
                continue
            call = read_call(node)
            body = call.rich is not None or bool(call.plain and call.plain.strip())
            yield Use(call.name, body, call.params)
            if call.spec is not None and call.spec.how == "wiki" and call.plain:
                trees.append(wiki.parse(call.plain, confluence=True))


def outcome(name: str, *, body: bool = False) -> Outcome:
    """How a macro is carried, from its name: what the analyser foresees. ``body``: whether it
    holds text, which a macro that is not known keeps. What a macro points to (a page, a file)
    may be missing when the import runs, and then it ends one step below this."""
    macro = known(name)
    if macro is not None:
        return "missing" if body and macro.how == "hidden" else macro.outcome
    if guards(name):
        return "missing"
    return "changed" if body else "missing"


def title(name: str) -> str:
    macro = known(name)
    return macro.title if macro is not None else name.strip()
