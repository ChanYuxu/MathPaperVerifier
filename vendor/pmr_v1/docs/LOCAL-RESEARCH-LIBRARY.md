# Local source and exact-context retrieval

`scripts/research_library.py` supplies a disposable SQLite FTS index for repeated
source reading and cross-route lemma discovery. It uses Python's standard library;
PDFs additionally need the already optional `pdftotext`. It makes no model/API
requests. Source documents, problem records and proof acceptance remain in their
existing authoritative locations. Deleting/rebuilding this cache loses no research.

Create a source manifest in a working directory, using real files and their actual
metadata. Relative paths are relative to this manifest:

```json
{"documents": [{"path": "sources/paper.txt", "title": "Original paper",
                "url": "https://example.org/paper", "locator": "author version"}]}
```

```sh
python3 scripts/research_library.py index --database .runtime/research-library.sqlite \
  --sources /absolute/work/sources.json \
  --facts /absolute/prover/run/artifacts/ACTUAL-ID/candidate.json
python3 scripts/research_library.py search --database .runtime/research-library.sqlite \
  'convex subscalable' --kind source --limit 5
python3 scripts/research_library.py search --database .runtime/research-library.sqlite \
  'secant' --kind fact --limit 5
```

`--facts` can be repeated. It indexes each exact statement with the original target,
definitions, supplied assumptions, complete written proof, dependency references and sources.
Target assumptions and local claim assumptions retain separate scopes; neither
replaces the other. Local definitions and citations are retained alongside the
target context. Missing assumptions are represented as null, never as no assumptions.
Dependency references are navigation leads; reopen the original candidate and
check the full transitive dependency closure before adopting a fact.
All hits explicitly have `acceptance=false` and `retrieval_only=true`. Even a
candidate's saved `proved` label is metadata, not a transferable proof certificate.

Source hits carry exact excerpts, line ranges, physical PDF page numbers when
available, file SHA-256 and optional original URL/locator. The query rechecks the
actual file before returning a hit. Changed, missing or linked source files are
omitted with an explanation; rebuild to adopt a new source version. Cache writes
are atomic and refuse frozen run directories and unrelated existing databases.
Queries use lexical relevance, not semantic proof search or exhaustive literature
coverage. Mathematical symbols and alternate terminology may need separate queries.
Kind filtering happens before ranking, and stale hits do not consume the result
limit. Literal CJK matches are included even in mixed-language queries with English
matches; exact CJK passages take precedence over the remaining FTS matches.

Collector reads the retrieved original text and compares exact problem/solution
scope. Prover treats retrieved facts as leads, rechecks their complete dependency
closure and hypotheses, and records any adopted premise through its existing source
or claim protocol. Verifier still compiles and audits the exact final project.
Writer attaches evidence to the designated manuscript hash; an old search result
or former manuscript review does not approve changed prose.

The browser remains a read-only research workbench. Retrieval caches and backend
metadata do not become homepage content. Public-facing panels show the mathematical
question, useful source excerpts, current result, concrete obstacles and next action.

## Methods adopted, 2026-10-22

- [OpenScholar](https://github.com/AkariAsai/OpenScholar) and
  [PaperQA2](https://github.com/Future-House/paper-qa): reuse source passages and
  preserve their locations, with another retrieval pass when support is missing.
- [Rethlas](https://github.com/frenzymath/Rethlas) and
  [Pharos](https://github.com/frenzymath/Pharos): reuse a fact with its original
  context and prerequisites, rather than copying a conclusion into another route.
- [Archon](https://github.com/frenzymath/Archon),
  [LeanFlow](https://github.com/epfl-lara/LeanFlow) and
  [LeanBlueprint](https://github.com/PatrickMassot/leanblueprint): expose a
  dependency-aware next-action frontier; independent unblocked work can continue.
  This is a planning view, not an added distributed scheduler or a proof verdict.
- [STORM](https://github.com/stanford-oval/storm) and
  [Overleaf](https://docs.overleaf.com/writing-and-editing/history-and-versioning):
  organize the article around supported claims and compare actual manuscript
  versions. The Writer's evidence reader requires matching manuscript hashes and
  the explicit current Verifier handoff before displaying a supported status.

No third-party model, server or project is installed or copied by this change.
It does not reproduce those systems' benchmark results or grant publication priority.
