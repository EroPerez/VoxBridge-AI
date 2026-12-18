"""Read-only Model Context Protocol server over the encrypted meeting history.

Exposes meetings_list and meeting_get through newline-delimited JSON-RPC on
stdio. No tool writes, deletes or reconfigures anything; transcripts are only
returned after local decryption with an explicitly provided key source.
"""
import argparse
import json
import sys
from pathlib import Path

from .history import HistoryStore, default_db, unlock_passphrase

PROTOCOL = "2024-11-05"
SERVER_INFO = {"name": "voxbridge-history", "version": "0.2.0"}
MAX_LINE = 64 * 1024
MAX_OUTPUT = 1024 * 1024
TOOLS = [
    {"name": "meetings_list",
     "description": "List stored meetings. Metadata only (id, timestamps, languages, retention); never transcript text.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "meeting_get",
     "description": "Read one stored meeting transcript (original and translation per segment) by numeric id.",
     "inputSchema": {"type": "object",
                     "properties": {"id": {"type": "integer", "minimum": 1}},
                     "required": ["id"]}},
]


def result(payload, request_id):
    return {"jsonrpc": "2.0", "result": payload, "id": request_id}


def error(code, message, request_id=None):
    return {"jsonrpc": "2.0", "error": {"code": code, "message": message}, "id": request_id}


def call_tool(name, arguments, store):
    if not isinstance(arguments, dict):
        raise ValueError("Invalid tool arguments")
    if name == "meetings_list":
        return json.dumps({"meetings": store.list_sessions()}, ensure_ascii=False)
    if name == "meeting_get":
        session_id = arguments.get("id")
        if not isinstance(session_id, int) or isinstance(session_id, bool) or session_id < 1:
            raise ValueError("Provide a positive integer meeting id")
        return json.dumps(store.get_session(session_id), ensure_ascii=False)
    raise ValueError("Unknown tool: " + str(name))


def handle(message, store):
    """Pure JSON-RPC dispatch; returns None for notifications."""
    if not isinstance(message, dict):
        return error(-32600, "Invalid request")
    request_id = message.get("id")
    method = message.get("method")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    is_request = "id" in message
    if not isinstance(method, str):
        return error(-32600, "Invalid request", request_id) if is_request else None
    try:
        if method == "initialize":
            version = params.get("protocolVersion")
            return result({"protocolVersion": version if isinstance(version, str) and version else PROTOCOL,
                           "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}, request_id)
        if method == "ping":
            return result({}, request_id)
        if method == "tools/list":
            return result({"tools": TOOLS}, request_id)
        if method == "tools/call":
            try:
                text = call_tool(params.get("name"), params.get("arguments"), store)
                if len(text) > MAX_OUTPUT:
                    raise ValueError("Meeting output exceeds limit")
                return result({"content": [{"type": "text", "text": text}]}, request_id)
            except (ValueError, TypeError) as exc:
                # Tool failures are results with isError, never raw tracebacks.
                return result({"content": [{"type": "text", "text": str(exc)}], "isError": True}, request_id)
    except Exception:
        return error(-32603, "Internal error", request_id) if is_request else None
    return error(-32601, "Method not found", request_id) if is_request else None


def serve(store, stream_in, stream_out):
    for line in stream_in:
        if len(line) > MAX_LINE:
            stream_out.write(json.dumps(error(-32600, "Line too large")) + "\n")
            stream_out.flush()
            continue
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            response = error(-32700, "Parse error")
        else:
            response = handle(message, store)
        if response is not None:
            stream_out.write(json.dumps(response, ensure_ascii=False) + "\n")
            stream_out.flush()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", help="History database path (default: data root)")
    parser.add_argument("--keyring-profile", help="Native OS vault profile holding the history key")
    parser.add_argument("--passphrase-file", help="File with the history passphrase")
    args = parser.parse_args(argv)
    path = Path(args.db) if args.db else default_db()
    try:
        if not path.is_file():
            raise ValueError("No meeting history yet; enroll first: python -m voxbridge.history enroll --keyring-profile NAME")
        store = HistoryStore(path, unlock_passphrase(args.keyring_profile, args.passphrase_file))
    except (ValueError, OSError) as exc:
        print("VoxBridge MCP:", exc, file=sys.stderr)
        return 1
    serve(store, sys.stdin, sys.stdout)
    store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())