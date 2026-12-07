"""Deterministic fake ACP v1 stdio server for testing `acp_agy_hermes` without network calls."""

from __future__ import annotations

import json
import os
import sys
import uuid


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main() -> int:
    auth_required = "--auth-required" in sys.argv[1:] or os.environ.get("FAKE_ACP_AUTH_REQUIRED") == "1"
    sessions: dict[str, dict] = {}
    next_srv_id = 100

    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        msg = json.loads(raw)
        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        if msg_id is None:
            continue

        if method == "initialize":
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": 1,
                        "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"resume": {}, "list": {}}},
                        "agentInfo": {"name": "Fake Antigravity ACP", "version": "0.0.1-test"},
                        "authMethods": [{"id": "oauth-personal", "name": "Google"}],
                    },
                }
            )
            continue

        if auth_required:
            _send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32000, "message": "Authentication required"}})
            continue

        if method == "session/new":
            sid = f"fake-sess-{uuid.uuid4().hex[:8]}"
            sessions[sid] = {"cwd": params.get("cwd", "."), "turns": 0, "mode": "default", "model": "gemini-4-hydrogen"}
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "sessionId": sid,
                        "models": {
                            "availableModels": [{"modelId": "gemini-4-hydrogen-high", "name": "Gemini 4 Hydrogen"}],
                            "currentModelId": "gemini-4-hydrogen-high",
                        },
                        "modes": {
                            "currentModeId": "default",
                            "availableModes": [{"id": "default", "name": "Default"}, {"id": "plan", "name": "Plan"}],
                        },
                        "configOptions": [
                            {
                                "id": "model",
                                "name": "Model",
                                "type": "select",
                                "currentValue": "gemini-4-hydrogen",
                                "options": [{"value": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen"}],
                            },
                            {
                                "id": "thought_level",
                                "name": "Thinking Level",
                                "type": "select",
                                "currentValue": "high",
                                "options": [{"value": "low"}, {"value": "medium"}, {"value": "high"}, {"value": "xhigh"}],
                            },
                            {
                                "id": "mode",
                                "name": "Mode",
                                "type": "select",
                                "currentValue": "default",
                                "options": [
                                    {"value": "default", "name": "Default"},
                                    {"value": "accept-edits", "name": "Accept edits"},
                                    {"value": "auto", "name": "Auto"},
                                    {"value": "plan", "name": "Plan"},
                                ],
                            },
                        ],
                    },
                }
            )
            continue

        if method in ("session/resume", "session/load"):
            sid = str(params.get("sessionId") or "")
            if sid not in sessions:
                sessions[sid] = {"cwd": params.get("cwd", "."), "turns": 1, "mode": "default", "model": "gemini-4-hydrogen"}
            _send({"jsonrpc": "2.0", "id": msg_id, "result": {"sessionId": sid, "configOptions": []}})
            continue

        if method == "session/list":
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"sessions": [{"sessionId": k, "cwd": v["cwd"]} for k, v in sessions.items()]},
                }
            )
            continue

        if method == "session/set_config_option":
            sid = str(params.get("sessionId") or "")
            if sid in sessions:
                sessions[sid][str(params.get("configId"))] = params.get("value")
            _send({"jsonrpc": "2.0", "id": msg_id, "result": {"configOptions": []}})
            continue

        if method == "session/close":
            sessions.pop(str(params.get("sessionId") or ""), None)
            _send({"jsonrpc": "2.0", "id": msg_id, "result": {}})
            continue

        if method == "session/prompt":
            sid = str(params.get("sessionId") or "")
            state = sessions.setdefault(sid, {"cwd": ".", "turns": 0, "mode": "default", "model": "gemini-4-hydrogen"})
            state["turns"] += 1
            prompt_blocks = params.get("prompt") or []
            prompt_text = " ".join(b.get("text", "") for b in prompt_blocks if isinstance(b, dict))

            _send(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {"sessionId": sid, "update": {"sessionUpdate": "session_info_update", "title": "Fake Turn"}},
                }
            )
            _send(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": sid,
                        "update": {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "Analyzing request."}},
                    },
                }
            )

            extra_notes: list[str] = []
            if "ASK_PERMISSION_EDIT" in prompt_text:
                next_srv_id += 1
                pid = next_srv_id
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": pid,
                        "method": "session/request_permission",
                        "params": {
                            "sessionId": sid,
                            "toolCall": {"title": "Edit note.txt", "kind": "edit", "locations": [{"path": "note.txt"}]},
                            "options": [
                                {"optionId": "allow_1", "name": "Allow", "kind": "allow_once"},
                                {"optionId": "deny_1", "name": "Deny", "kind": "reject_once"},
                            ],
                        },
                    }
                )
                reply = json.loads(sys.stdin.readline())
                extra_notes.append(f"perm={reply.get('result', {}).get('outcome', {})}")

            if "ASK_PERMISSION_EXEC" in prompt_text:
                next_srv_id += 1
                pid = next_srv_id
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": pid,
                        "method": "session/request_permission",
                        "params": {
                            "sessionId": sid,
                            "toolCall": {"title": "Run shell command", "kind": "execute"},
                            "options": [
                                {"optionId": "allow_1", "name": "Allow", "kind": "allow_once"},
                                {"optionId": "deny_1", "name": "Deny", "kind": "reject_once"},
                            ],
                        },
                    }
                )
                reply = json.loads(sys.stdin.readline())
                extra_notes.append(f"exec_perm={reply.get('result', {}).get('outcome', {})}")

            if "READ_ENV_SECRET" in prompt_text:
                next_srv_id += 1
                pid = next_srv_id
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": pid,
                        "method": "fs/read_text_file",
                        "params": {"sessionId": sid, "path": ".env"},
                    }
                )
                reply = json.loads(sys.stdin.readline())
                extra_notes.append(f"fs_err={reply.get('error', {}).get('code')}")

            extra_note = (" " + " ".join(extra_notes)) if extra_notes else ""

            _send(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": sid,
                        "update": {
                            "sessionUpdate": "tool_call",
                            "toolCallId": "tc-1",
                            "title": "Workspace check",
                            "kind": "read",
                            "status": "completed",
                        },
                    },
                }
            )
            _send(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": sid,
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {
                                "type": "text",
                                "text": f"ECHO({state['turns']},{state.get('mode')}): {prompt_text}{extra_note}",
                            },
                        },
                    },
                }
            )
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"stopReason": "end_turn", "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15}},
                }
            )
            continue

        _send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Unknown method {method}"}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
