# 42. The Hindsight Plugin Replaces the Repository Bridge

Date: 2026-12-31

## Status

Accepted. Supersedes [ADR-0013](0013-hindsight-semantic-memory-mcp.md).

## Context

[ADR-0013](0013-hindsight-semantic-memory-mcp.md) gave this repository its own bridge to Hindsight, a memory service for coding agents: an MCP server (`scripts/hindsight_mcp_server.py`), a port-forward supervisor (`scripts/tunnel_hindsight.py`) and an offline buffer file.

- Hindsight now ships a plugin for coding agents that stores and recalls memory by itself.
- The bridge called `/banks/{bank}/retain` and `/banks/{bank}/recall`. The interface description of server 1.4.1 has neither path.
- The bridge wrote the MCP protocol by hand, reported a fixed version number, defaulted to the bank of the repository's former name and needed a terminal that stays open (issue #240).

An image forge does not need to maintain a memory client.

## Decision

1. The bridge, the supervisor and their tests are removed, and `.mcp.json` and `.agents/mcp_config.json` no longer declare a `hindsight` server.
2. Memory is set up per workstation with the Hindsight plugin. This repository neither configures nor requires it.
3. The other servers that ADR-0013 introduced, `cauda-kb` and `context7`, stay in both manifests.

## Consequences

- **Positive**: about 500 lines of client code, its hand-written protocol handling and its foreground process are gone, and with them four rows of the repository audit.
- **Negative**: the bridge replaced private addresses and home paths before it stored a fact. That filter goes with it, so what the plugin may store is decided by the plugin's own configuration.
- **Neutral**: an existing `.workingdir/memory/hindsight-local-buffer.json` is ignored by git and stays where it is. Nothing sends its pending facts any more.

## References

- [ADR-0013](0013-hindsight-semantic-memory-mcp.md): the superseded bridge.
- `.mcp.json`, `.agents/mcp_config.json`, `tests/test_mcp_manifests.py`, issue #240.
