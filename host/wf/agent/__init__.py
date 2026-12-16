"""Optional WaveForge agent layer.

Off by default: nothing in ``wf`` outside this package imports it, and the two command
modules (``wf.commands.agent`` and ``wf.commands.mcp``) import it only when one of their
sub-commands runs. Importing this package loads no provider, no model and no network code.

Layers, from the bottom:

* ``project``    project-scoped paths (traversal and symlink rejection), in-memory validation
* ``cscan``      small C/C++ tokenizer and function-body scanner
* ``checks``     deterministic analysers (architecture rules and user-code rules)
* ``catalogue``  known components, board packs and transports, selected by id
* ``audit``      hash-chained, scrubbed audit log and its verifier (WF-SEC-05)
* ``approvals``  human approvals bound to proposal content; none from an agent (WF-SEC-06)
* ``runner``     isolated runner for the programs the layer starts (WF-SEC-02)
* ``proposals``  typed model edits and user-file patches that never write the model
* ``tools``      the tool kernel: typed tools, schema validation, caps, audit log, manifest
* ``mcp_server`` the kernel served over MCP (stdio)
* ``providers``  mock / Anthropic / OpenAI-compatible chat providers (lazy network use)
* ``assistant``  rule-based router, bounded tool-use loop and the draft flow
"""
from __future__ import annotations

AGENT_API_VERSION = "0.1.0"
