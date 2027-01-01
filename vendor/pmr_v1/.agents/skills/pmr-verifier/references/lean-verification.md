# Shared Lean tasks and actual evidence

## Step 5. Checks and review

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
    A("Current source<br/>and Lean project") --> B("Build, types, axioms<br/>Placeholder scan")
    B --> C("Isolated rebuild<br/>Kernel replay")
    C --> D("Bind receipts<br/>and diagnostics")
    D -->|"Evidence packet"| E("<b>Independent Agent</b><br/>Reviews proof<br/>against source")
    E -.->|"Review finding"| F("<b>Steps 2–5</b><br/>Recheck")
    E -->|"Review record"| G("<b>Step 6</b><br/>Acceptance")

    classDef review fill:#EAF8F3,stroke:#83BCAE,color:#134638,stroke-width:1.2px;
    class E review;
    classDef milestone fill:#E7EFFD,stroke:#A3B9E1,color:#1D3763,stroke-width:1.2px;
    class G milestone;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
    linkStyle 3,5 stroke:#1A856E,color:#116653,stroke-width:1.9px;
    linkStyle 4 stroke:#1A856E,color:#116653,stroke-width:1.5px,stroke-dasharray:5 4;
```

Follow the [Step 5 Lean checks and integrated review](check-tools.md).
