# Graph schema

Scanner output is a JSON object with `meta`, `nodes`, and `edges`.

- `meta.schemaVersion` is the integer contract version. Increment it when a consumer must change to read new required fields.
- `meta.language` names the scanned language or comma-separated languages; `meta.languages` lists merged languages; `meta.project` is the scanned root; `meta.files` is the number of nodes.
- Every node has a unique string `id`. Existing optional fields such as `label`, `sub`, `path`, `phase`, `info`, colors, and action metadata are preserved. Mixed-language scans add `language` to each node.
- Every edge has `from` and `to` IDs that refer to nodes in the same graph, plus a `type`. Scanner-specific optional fields (call sites, return types, handlers, paths, and display metadata) are preserved.
- Optional `roles` contains conservative visual hints with `type`, `icon`, `label`, `confidence`, and source `evidence`. A `start` role is based on a detected main entry point; API, database, storage, messaging, and UI roles are pattern-based hints, not runtime proof.
- Merged scans namespace IDs with a language prefix, such as `Python::src_main`, to avoid collisions. Edges are remapped with their nodes. Cross-language relationships are not inferred yet.

`scanners.graph_contract.normalize_graph` validates this boundary after each scanner runs and after graph merging.

The optional `classGraph` contains its own `nodes` and `edges` for the Compile, Composition, and Runtime class views. Each class node has a `fileId`, `path`, and `line` for source navigation. Files without detected types can appear as module nodes. Edges include detected inheritance, implementation, type references, construction relationships, and calls. Runtime calls are mapped to classes when the receiver can be identified. Some ambiguous calls are available only in the Files view. Name resolution skips ambiguous declarations where possible. These are static hints and do not establish runtime behavior. The top-level file graph continues to serve Actions playback.
