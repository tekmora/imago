# 42. The Hindsight Plugin Replaces the Repository Bridge

Date: 2026-12-31

## Status

Accepted. Supersedes [ADR-0013](0013-hindsight-semantic-memory-mcp.md).

## Context

[ADR-0013](0013-hindsight-semantic-memory-mcp.md) gave this repository its own bridge to Hindsight, a memory service for coding agents: an MCP server (`scripts/hindsight_mcp_server.py`), a port-forward supervisor (`scripts/tunnel_hindsight.py`) and an offline buffer file.

- Hindsight ships a plugin for coding agents. Its hooks store each session and its tools search what was stored.
- The bridge called `/v1/{tenant}/banks/{bank}/retain` and `/v1/{tenant}/banks/{bank}/recall`. The published interface of server 1.4.1 has neither path: it stores under `/v1/default/banks/{bank_id}/memories` and recalls under `/v1/default/banks/{bank_id}/memories/recall`.
- The bridge wrote the MCP protocol by hand, reported a fixed version number, defaulted to the bank of the repository's former name and reached the cluster only while someone kept a port-forward running (issue #240).

An image forge does not need to maintain a memory client.

## Decision

1. The bridge, the supervisor and their tests are removed, and `.mcp.json` and `.agents/mcp_config.json` no longer declare a `hindsight` server.
2. Memory is set up per workstation with the Hindsight plugin. This repository neither configures nor requires it.
3. The other servers that ADR-0013 introduced, `cauda-kb` and `context7`, stay in both manifests.

## Consequences

- **Positive**: about 500 lines of client code, its hand-written protocol handling and its port-forward supervisor are gone, and with them the four audit rows listed in issue #240.
- **Negative**: the bridge replaced private addresses and home paths before it stored a fact. That filter goes with it, so what the plugin may store is decided by the plugin's own configuration.
- **Neutral**: an existing `.workingdir/memory/hindsight-local-buffer.json` is ignored by git and stays where it is. Nothing sends its pending facts any more.

## References

- [ADR-0013](0013-hindsight-semantic-memory-mcp.md): the superseded bridge.
- Hindsight plugin: npm package `@vectorize-io/hindsight-coding-agents` 0.10.1, its session hooks and the tools `hindsight_search_pages` and `hindsight_reflect`, read 2026-12-31.
- Hindsight 1.4.1, `hindsight-docs/static/openapi.json` at tag `v1.4.1` of the `vectorize-io/hindsight` repository, read 2026-12-31.
- `.mcp.json`, `.agents/mcp_config.json`, `tests/test_mcp_manifests.py`, issue #240.
