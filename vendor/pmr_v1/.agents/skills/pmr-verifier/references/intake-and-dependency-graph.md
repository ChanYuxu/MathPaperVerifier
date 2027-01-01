# Verifier intake and dependency graph

## Step 1. Intake and freezing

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
    A("Identify source,<br/>scope and proof route") --> B(["Resume<br/>same intake?"])
    B -->|"Yes"| C("Use frozen inputs<br/>and saved checkpoint")
    B -->|"New or changed"| D("Check manifest<br/>and record gaps")
    D --> E("<b>new verifier</b><br/>Freeze input, task, rules")
    E --> F("<b>Step 2</b><br/>Inventory")

    classDef milestone fill:#E7EFFD,stroke:#A3B9E1,color:#1D3763,stroke-width:1.2px;
    class B,F milestone;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
```

Follow the [Step 1 intake tools](intake-tools.md) for handoff verification,
input freezing, PDF page rendering and resuming an intake. The Agent identifies
the authorized source and scope, checks mathematical content and records gaps.
Carry the frozen input and task into Step 2.
Use the [edition and missing-material register](verification-contract-tools.md#steps-12-edition-and-missing-materials).

## Step 2. Inventory and dependency graph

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
    A("Inventory and bind<br/>source nodes") --> B("Record<br/>dependency roles")
    B --> C("<b>checkpoint</b><br/>Freeze and check graph")
    C -->|"Frozen graph"| D("<b>Independent Agent</b><br/>Checks coverage and edges")
    C -.->|"Structural issue"| A
    D -.->|"Coverage or edge issue"| A
    D -->|"Reviewed graph"| E("<b>Step 3</b><br/>Translate ready nodes")

    classDef review fill:#EAF8F3,stroke:#83BCAE,color:#134638,stroke-width:1.2px;
    class D review;
    classDef milestone fill:#E7EFFD,stroke:#A3B9E1,color:#1D3763,stroke-width:1.2px;
    class E milestone;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
    linkStyle 2 stroke:#1A856E,color:#116653,stroke-width:1.9px;
    linkStyle 4 stroke:#1A856E,color:#116653,stroke-width:1.5px,stroke-dasharray:5 4;
    linkStyle 3 stroke:#6E7C92,color:#475976,stroke-width:1.5px,stroke-dasharray:5 4;
```

Follow the [Step 2 inventory tools](inventory-tools.md).
Use the [compound statement, clause and risk register](verification-contract-tools.md#steps-23-compound-statements-clauses-and-risks).
