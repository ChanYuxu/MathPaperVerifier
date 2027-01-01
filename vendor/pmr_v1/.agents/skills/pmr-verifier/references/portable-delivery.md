# Portable Verifier delivery

```mermaid
---
config:
  theme: base
  themeVariables:
    fontFamily: "system-ui, sans-serif"
    primaryColor: "#F8FAFD"
    primaryTextColor: "#182941"
    primaryBorderColor: "#B6C6DC"
    lineColor: "#416BC8"
    edgeLabelBackground: "#EDF2F9"
    clusterBkg: "#EFF4FC"
    clusterBorder: "#B9CBE5"
    titleColor: "#233C62"
  themeCSS: |
    .node rect { rx: 9px; ry: 9px; }
    .cluster rect { rx: 12px; ry: 12px; stroke-dasharray: 4 3; }
    .marker path { fill: context-stroke; stroke: context-stroke; }
    .flowchart-link { stroke-linecap: round; stroke-linejoin: round; }
    .edgeLabel .labelBkg:not(:empty) { background-color: #EDF2F9; border-radius: 4px; }
  flowchart: { nodeSpacing: 19, rankSpacing: 24, padding: 8 }
---
flowchart LR
    A("Exact verified<br/>version") --> B("Stage Lean<br/>sources and pins")
    B --> C("Package ZIP<br/>and HTML")
    C --> D("Offline HTML<br/>Test download")
    C --> E("Extract ZIP<br/>Clean build")
    D --> F(["Checks clear?"])
    E --> F
    F -.->|"Packaging issue"| B
    F -->|"Ready"| G("Deliver files<br/>and check results")

    classDef milestone fill:#E7EFFD,stroke:#A3B9E1,color:#1D3763,stroke-width:1.2px;
    class G milestone;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
    linkStyle 6 stroke:#6E7C92,color:#475976,stroke-width:1.5px,stroke-dasharray:5 4;
```

Use [the Step 7 source ZIP option](delivery-tools.md#include-a-lean-source-zip-when-requested)
for the exact frozen project. Use this section when a recipient also needs an
adapted layout or a launcher.

For a custom recipient package, place the standalone reader at `index.html`
alongside the Lean project, and supply the HTML separately if requested.
Include the current numbered
dependency view, numbered source/declaration index, Lean source navigation and
downloadable Lean project. Opening the page requires no server or Lean toolchain.

Stage the project under `lean/` with every needed local Lean module, its
recorded origin, a pinned toolchain, Lake configuration and dependency lock.
Preserve elaboration-affecting options. Record the reproducible build command
in the README. For one-click checking, include explicit launchers for the
requested platforms that execute the verified build targets in `lean/`.
Use the exact targets from `reproduction.json` when the module scope is unchanged.
A fresh installation may need network access for pinned dependencies.
Limit the package to intended material. Exclude the author's checkout, build
caches and credentials. Include the private manuscript or its excerpts only
when the user specifically requests sharing them.

Use a compatible packager if available. In the shared research workspace,
LeanPaperReader's `share_paper.py` can pack a registered paper with a current
Atlas and a reviewed standalone TOML stage. Its own `PORTABLE-LEAN-DELIVERY.md`
describes its exact layout and reuse-lock options. Verify the staging support
before using it. The [standard offline report](source-archive-and-workbench.md#offline-report)
is part of every Verifier evidence export. Apply the sharing scope before
preparing a recipient's package.

Verify the final ZIP membership, checksums, links and embedded project. Open
the standalone HTML without adjacent files or network and exercise source
navigation and the embedded download. Extract the actual delivered ZIP into a
fresh directory and run the recorded build with its pinned dependencies and
no package-local build outputs. Compare actual source-facing types when changing
package layout. Record the commands, results and dependency caches actually
used, as well as any launcher that could only be inspected. Report portability,
Lean checks, source fidelity, independent review and human approval separately.
