---
name: antigravity-acp
description: Delegate coding, codebase analysis, and planning tasks to Google's official Antigravity ACP agent (`agy acp`) while preserving Hermes orchestration and ToS boundaries.
---

# Delegating to Google Antigravity via Official ACP

Use `antigravity_delegate` whenever a task benefits from Antigravity's native agent loop, repository indexing, file diffing, or Google AI Pro/Enterprise/Gemini quota through the official `agy acp` server.

## Best Practices

1. **Check readiness first if unsure:** Call `antigravity_status` to verify `agy` is authenticated and see available models and modes.
2. **Choose the safest mode for the task:**
   - Use `mode: "plan"` for codebase audits, architecture design, or read-only reviews.
   - Use `mode: "accept-edits"` when Antigravity should edit files inside the workspace without interrupting for file write prompts.
   - Use `mode: "auto"` only when sandboxed commands and edits inside the project workspace are expected.
3. **Preserve multi-turn context:** Keep `continue_conversation: true` (default) for iterative follow-up prompts on the same workspace, or pass `session_id` explicitly.
4. **Always inspect outcomes:** Antigravity returns `text`, `tool_calls`, `plan`, `permission_events`, and `usage`. Review what files or commands Antigravity touched before concluding.
5. **Clean up long-lived sessions when finished:** Use `antigravity_sessions(action="close", session_id=...)` if you spawned a temporary session in an isolated directory.
