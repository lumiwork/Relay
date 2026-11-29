"""Browser authorization and tool calls for Notion's hosted MCP service."""

import base64
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

from relay import RelayError, transfer_file


HOST = "mcp.notion.com"
ISSUER = f"https://{HOST}"
RESOURCE = ISSUER + "/mcp"
PROTOCOL = "2025-06-18"


def exchange(fields):
    return post("/token", urlencode(fields), {"Content-Type": "application/x-www-form-urlencoded"})[0]


def post(path, body, headers, request_id=None):
    conn = http.client.HTTPSConnection(HOST, timeout=60)
    try:
        conn.request("POST", path, body, headers)
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise RelayError(f"Notion returned HTTP {response.status}.")
        session = response.getheader("Mcp-Session-Id")
        if request_id is None and path == "/mcp":
            return {}, session
        if response.getheader("Content-Type", "").startswith("text/event-stream"):
            lines = []
            while line := response.readline(1_000_001):
                if len(line) > 1_000_000 or len(lines) > 50:
                    raise RelayError("Notion returned an oversized event.")
                line = line.rstrip(b"\r\n")
                if line.startswith(b"data:"):
                    lines.append(line[5:].lstrip())
                elif not line and lines:
                    message = json.loads(b"\n".join(lines))
                    lines.clear()
                    if message.get("id") == request_id:
                        return message, session
            raise RelayError("Notion closed the response before returning a result.")
        body = response.read(20_000_001)
        if len(body) > 20_000_000:
            raise RelayError("Notion returned an oversized response.")
        return json.loads(body), session
    finally:
        conn.close()


def sign_in():
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    callback = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            parsed = urlsplit(self.path)
            params = parse_qs(parsed.query)
            valid = (parsed.path == "/callback" and params.get("state") == [state]
                     and params.get("iss", [ISSUER]) == [ISSUER])
            if valid:
                callback.update(params)
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Return to Relay to finish signing in." if valid else b"Invalid callback.")

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        server.timeout = 1
        redirect = f"http://127.0.0.1:{server.server_port}/callback"
        registration, _ = post("/register", json.dumps({
            "client_name": "Relay", "redirect_uris": [redirect],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }), {"Content-Type": "application/json"})
        client = registration["client_id"]
        url = ISSUER + "/authorize?" + urlencode({
            "client_id": client, "redirect_uri": redirect, "scope": "default", "resource": RESOURCE,
            "response_type": "code", "state": state, "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        if not webbrowser.open(url):
            raise RelayError("Relay could not open your browser for Notion sign-in.")
        deadline = time.monotonic() + 180
        while not callback and time.monotonic() < deadline:
            server.handle_request()
    if "code" not in callback:
        raise RelayError("Notion sign-in was cancelled or timed out.")
    token = exchange({"client_id": client, "code": callback["code"][0], "redirect_uri": redirect,
                      "grant_type": "authorization_code", "code_verifier": verifier, "resource": RESOURCE})
    return {"client_id": client, **token, "expires": time.time() + token.get("expires_in", 3600)}


def access(credential, update):
    if not credential.get("access_token") or time.time() >= credential["expires"] - 60:
        if not credential.get("refresh_token"):
            raise RelayError("Reconnect Notion to continue.")
        token = exchange({"client_id": credential["client_id"], "grant_type": "refresh_token",
                          "refresh_token": credential["refresh_token"], "resource": RESOURCE})
        credential = {**credential, **token, "expires": time.time() + token.get("expires_in", 3600)}
        update(credential)
    return credential["access_token"]


def operation(credential, action, body, destination, update):
    arguments = json.loads(transfer_file(body).read_bytes()) if body else {}
    if not isinstance(arguments, dict):
        raise RelayError("Notion tool arguments must be a JSON object.")
    headers = {"Authorization": "Bearer " + access(credential, update),
               "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}

    def rpc(method, params, request_id=None):
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            payload["id"] = request_id
        response, session = post("/mcp", json.dumps(payload), headers, request_id)
        if request_id is not None and (response.get("id") != request_id or "result" not in response):
            raise RelayError("Notion rejected the operation.")
        return response.get("result"), session

    initialized, session = rpc("initialize", {
        "protocolVersion": PROTOCOL, "capabilities": {},
        "clientInfo": {"name": "Relay", "version": "1.0"},
    }, 1)
    version = initialized.get("protocolVersion")
    if version not in ("2025-11-25", PROTOCOL, "2025-03-26", "2024-11-05"):
        raise RelayError("Notion requested an unsupported MCP protocol version.")
    headers["MCP-Protocol-Version"] = version
    if session:
        headers["Mcp-Session-Id"] = session
    rpc("notifications/initialized", {})
    method, params = ("tools/list", arguments) if action == "list" else (
        "tools/call", {"name": action, "arguments": arguments}
    )
    result, _ = rpc(method, params, 2)
    if isinstance(result, dict) and result.get("isError"):
        raise RelayError("Notion reported a tool error. Check the arguments and workspace permissions.")
    with destination.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False)
    return "Notion completed"
