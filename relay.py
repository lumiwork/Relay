"""Relay desktop and command-line connector workspace."""

import argparse
import base64
from contextlib import closing, contextmanager
import ctypes
from ctypes import wintypes
from getpass import getpass
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import uuid
import webbrowser
import sys


ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Relay"
TRANSFERS = ROOT / "Transfers"
SERVICES = {
    "SSH": ("OpenSSH", ""),
    "Gmail": ("Google OAuth", "gmail.googleapis.com"),
    "Google Drive": ("Google OAuth", "www.googleapis.com"),
    "Google APIs": ("Google OAuth", ""),
    "GitHub": ("Browser sign-in", "api.github.com"),
    "ElevenLabs": ("Browser sign-in", "api.elevenlabs.io"),
    "Slack": ("Workspace sign-in", "slack.com"),
    "Notion": ("Browser sign-in", "mcp.notion.com"),
    "Dropbox": ("Browser sign-in", "api.dropboxapi.com"),
    "Netlify": ("API token", "api.netlify.com"),
    "Cloudflare": ("API token", "api.cloudflare.com"),
    "Hugging Face": ("API token", "huggingface.co"),
    "Supabase": ("API token", "api.supabase.com"),
}
TOKEN_PROVIDERS = ("Netlify", "Cloudflare", "Hugging Face", "Supabase")
WORKSPACE_PROVIDERS = {"slack": "Slack", "notion": "Notion", "dropbox": "Dropbox"}
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD")
SCOPES = {
    "Gmail": "https://www.googleapis.com/auth/gmail.modify https://www.googleapis.com/auth/gmail.send",
    "Google Drive": "https://www.googleapis.com/auth/drive",
}
GOOGLE_CLIENT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).with_name("relay_google_client.json")
GOOGLE_PROFILES = {
    "gmail": ("Gmail", "", SCOPES["Gmail"]),
    "drive": ("Google Drive", "", SCOPES["Google Drive"]),
    "calendar": ("Google APIs", "calendar.googleapis.com", "https://www.googleapis.com/auth/calendar"),
    "docs": ("Google APIs", "docs.googleapis.com", "https://www.googleapis.com/auth/documents"),
    "sheets": ("Google APIs", "sheets.googleapis.com", "https://www.googleapis.com/auth/spreadsheets"),
    "slides": ("Google APIs", "slides.googleapis.com", "https://www.googleapis.com/auth/presentations"),
}


class RelayError(Exception):
    pass


@contextmanager
def database():
    ROOT.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(ROOT / "relay.sqlite")) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS profiles
            (name TEXT PRIMARY KEY, service TEXT, target TEXT, secret BLOB)""")
        db.execute("""CREATE TABLE IF NOT EXISTS jobs
            (id TEXT PRIMARY KEY, profile TEXT, action TEXT, created TEXT, status TEXT, detail TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS variables
            (uuid TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, secret BLOB NOT NULL)""")
        yield db


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def protect(data, encrypt):
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), buffer)
    result = Blob()
    api = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = api.CryptProtectData if encrypt else api.CryptUnprotectData
    operation.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    operation.restype = wintypes.BOOL
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise RelayError("Windows could not access the saved credential.")
    free = ctypes.windll.kernel32.LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        free(result.data)


def save_profile(name, service, target="", credential=None):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", name):
        raise RelayError("Use a profile name with letters, numbers, dots, dashes or underscores.")
    if service == "SSH":
        if credential is None and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,252}", target):
            raise RelayError("Enter your OpenSSH host alias.")
    elif service == "Google APIs":
        if not re.fullmatch(r"(?:[a-z0-9-]+\.)+googleapis\.com", target):
            raise RelayError("Enter a Google API hostname such as calendar.googleapis.com.")
        if target in ("oauth2.googleapis.com", "iamcredentials.googleapis.com", "sts.googleapis.com"):
            raise RelayError("Choose a Google resource API.")
    else:
        target = SERVICES[service][1]
    secret = protect(json.dumps(credential).encode(), True) if credential is not None else None
    try:
        with database() as db:
            db.execute("INSERT INTO profiles VALUES (?, ?, ?, ?)", (name, service, target, secret))
    except sqlite3.IntegrityError as exc:
        raise RelayError("That profile name already exists.") from exc


def profiles():
    with database() as db:
        return [dict(row) for row in db.execute("SELECT name, service, target FROM profiles ORDER BY name")]


def remove_profile(name):
    with database() as db:
        if not db.execute("DELETE FROM profiles WHERE name = ?", (name,)).rowcount:
            raise RelayError("Profile does not exist.")


def eleven_browser_profile(name):
    with database() as db:
        row = db.execute("SELECT secret FROM profiles WHERE name = ? AND service = 'ElevenLabs'", (name,)).fetchone()
    return bool(row and isinstance(json.loads(protect(row["secret"], False)), dict))


def jobs():
    with database() as db:
        return [dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY rowid DESC LIMIT 100")]


def oauth_token(fields):
    conn = http.client.HTTPSConnection("oauth2.googleapis.com", timeout=30)
    try:
        conn.request("POST", "/token", urlencode(fields), {
            "Content-Type": "application/x-www-form-urlencoded",
        })
        response = conn.getresponse()
        payload = response.read(128_000)
        if response.status != 200:
            raise RelayError(f"Google rejected the sign-in or refresh (HTTP {response.status}).")
        return json.loads(payload)
    finally:
        conn.close()


def openssh(program):
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows"))
               / "System32" / "OpenSSH" / f"{program}.exe")


def validate_ssh_password(password):
    if not password or any(c in password for c in ("\x00", "\r", "\n")) or len(password.encode("utf-8")) > 1024:
        raise RelayError("Enter a password between 1 and 1024 bytes on a single line.")


def ssh_password_profile(name, address, username, port=22, *, password):
    validate_ssh_password(password)
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}", username) or not 1 <= port <= 65535:
        raise RelayError("Enter a valid SSH username and port.")
    address = address.strip().removeprefix("[").removesuffix("]")
    if ":" in address:
        try:
            address = str(ipaddress.IPv6Address(address))
        except ValueError as exc:
            raise RelayError("Enter a valid IPv6 address.") from exc
        if "%" in address:
            raise RelayError("Use IPv6 without a network interface suffix.")
    elif not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", address):
        raise RelayError("Enter a hostname or IP address.")

    save_profile(name, "SSH", address, {"username": username, "port": port, "password": password})


def set_ssh_password(name, password):
    validate_ssh_password(password)
    with database() as db:
        profile = db.execute("SELECT secret FROM profiles WHERE name = ? AND service = 'SSH'", (name,)).fetchone()
        if profile is None or not profile["secret"]:
            raise RelayError("Create a direct SSH profile with its server address and username first.")
        connection = json.loads(protect(profile["secret"], False))
        connection["password"] = password
        db.execute("UPDATE profiles SET secret = ? WHERE name = ?",
                   (protect(json.dumps(connection).encode(), True), name))


def ssh_terminal(name, new_window=False):
    with database() as db:
        profile = db.execute("SELECT * FROM profiles WHERE name = ? AND service = 'SSH'", (name,)).fetchone()
    if profile is None:
        raise RelayError("Select a saved SSH profile.")
    connection = json.loads(protect(profile["secret"], False)) if profile["secret"] else {}
    if not connection.get("password"):
        raise RelayError("Set an SSH password before connecting. Use ssh-password PROFILE for a direct SSH profile.")
    if new_window:
        launch_console("ssh", name)
        return 0
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RelayError("Open SSH in an interactive terminal.")
    from ssh_console import open_session
    return open_session(profile["target"], connection)


def launch_console(*args):
    launcher = Path(sys.executable)
    if getattr(sys, "frozen", False):
        argv = [str(launcher.with_name("relay.exe"))]
    else:
        if launcher.name.lower() == "pythonw.exe":
            launcher = launcher.with_name("python.exe")
        argv = [str(launcher), __file__]
    subprocess.Popen([*argv, *args], creationflags=subprocess.CREATE_NEW_CONSOLE)


def read_ssh_password():
    if not sys.stdin.isatty():
        raise RelayError("Set the password from an interactive terminal or the desktop app.")
    return getpass("SSH password: ")


def read_secret():
    if not sys.stdin.isatty():
        raise RelayError("Create variables from an interactive terminal.")
    return getpass("Variable value: ")


def google_login(client_file, scopes):
    source = Path(client_file) if client_file else GOOGLE_CLIENT
    try:
        client = json.loads(source.read_text(encoding="utf-8"))["installed"]
        identity = {key: client[key] for key in ("client_id", "client_secret")}
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise RelayError("The Google desktop client configuration is missing or invalid.") from exc
    if not scopes.strip():
        raise RelayError("Enter the OAuth scopes for this Google API.")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query)
            valid = parsed.path == "/callback" and query.get("state") == [state]
            if valid:
                result.update(query)
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Return to Relay to finish signing in." if valid else b"Invalid callback.")

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        server.timeout = 1
        redirect = f"http://127.0.0.1:{server.server_port}/callback"
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": identity["client_id"], "redirect_uri": redirect, "scope": scopes,
            "response_type": "code", "state": state, "code_challenge": challenge,
            "code_challenge_method": "S256", "access_type": "offline",
            "prompt": "select_account consent",
        })
        if not webbrowser.open(url):
            raise RelayError("Relay could not open your browser for Google sign-in.")
        deadline = time.monotonic() + 180
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if "code" not in result:
        raise RelayError("Google sign-in was cancelled or timed out.")
    token = oauth_token(dict(identity, code=result["code"][0], redirect_uri=redirect,
                             grant_type="authorization_code", code_verifier=verifier))
    if "refresh_token" not in token:
        raise RelayError("Google did not grant offline access.")
    return dict(identity, refresh_token=token["refresh_token"])


def transfer_file(name):
    if name and re.fullmatch(r"[0-9a-f]{32}/result", name):
        path = TRANSFERS / name
        if path.is_file() and path.resolve() == TRANSFERS.resolve() / name:
            return path
        raise RelayError("The job result is unavailable.")
    if not name or not re.fullmatch(r"[\w.-]+", name) or name in (".", ".."):
        raise RelayError("Choose a single filename from the Transfers folder.")
    path = TRANSFERS / name
    if not path.is_file() or path.resolve().parent != TRANSFERS.resolve():
        raise RelayError("Place the input file in the Transfers folder first.")
    return path


def api(profile, method, endpoint, body, content_type, destination):
    if method not in METHODS or not endpoint.startswith("/") or endpoint.startswith("//"):
        raise RelayError("Enter a supported HTTP method and a relative API path beginning with /.")
    parsed = urlsplit(endpoint)
    if parsed.netloc or parsed.fragment or any(ord(c) <= 32 or c == "\\" for c in endpoint):
        raise RelayError("The API path contains unsupported characters.")
    credential = json.loads(protect(profile["secret"], False))
    service = profile["service"]
    headers = {"User-Agent": "Relay/1.0", "Accept": "*/*"}
    if service in TOKEN_PROVIDERS:
        headers["Authorization"] = "Bearer " + credential
    elif service == "Slack":
        from workspace_connections import slack_token, valid_slack_path
        if not valid_slack_path(parsed.path) or parsed.path.startswith("/api/oauth."):
            raise RelayError("Enter a Slack Web API path such as /api/auth.test.")
        headers["Authorization"] = "Bearer " + slack_token(credential)
    elif service in ("Notion", "Dropbox"):
        raise RelayError(f"Use the {service.lower()} command for this profile.")
    elif service == "ElevenLabs":
        if isinstance(credential, dict):
            raise RelayError("Use the eleven command for ElevenLabs browser profiles.")
        headers["xi-api-key"] = credential
    elif service == "GitHub":
        if isinstance(credential, dict):
            from browser_login import github_token
            credential = github_token(credential)
        headers["Authorization"] = "Bearer " + credential
    else:
        token = oauth_token(dict(credential, grant_type="refresh_token"))
        headers["Authorization"] = "Bearer " + token["access_token"]
    target = profile["target"]
    if service == "Google APIs" and target == "calendar.googleapis.com":
        target = "www.googleapis.com"
    conn = http.client.HTTPSConnection(target, timeout=90)
    try:
        if body:
            source = transfer_file(body)
            headers["Content-Type"] = content_type or mimetypes.guess_type(source.name)[0] or "application/octet-stream"
            with source.open("rb") as stream:
                headers["Content-Length"] = str(os.fstat(stream.fileno()).st_size)
                conn.request(method, endpoint, stream, headers)
        else:
            conn.request(method, endpoint, headers=headers)
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise RelayError(f"The API returned HTTP {response.status}.")
        with destination.open("xb") as output:
            if service == "Slack":
                data = response.read(20_000_001)
                if len(data) > 20_000_000:
                    raise RelayError("Slack returned an oversized response.")
                result = json.loads(data)
                if not result.get("ok"):
                    error = result.get("error", "")
                    detail = error if re.fullmatch(r"[a-z_]{1,64}", error) else "request_failed"
                    raise RelayError(f"Slack reported {detail}.")
                output.write(data)
            else:
                shutil.copyfileobj(response, output)
        return f"HTTP {response.status}"
    finally:
        conn.close()


def sftp(profile, action, remote, body, destination):
    if not remote.startswith("/") or any(ord(c) < 32 or c in {'\\', '"', '*', '?', '[', ']'} for c in remote):
        raise RelayError("Enter an absolute remote path without quotes, wildcards, or control characters.")
    if action == "upload":
        command = f'put "{transfer_file(body).as_posix()}" "{remote}"'
    elif action == "download":
        command = f'get "{remote}" "{destination.as_posix()}"'
    elif action == "list":
        command = f'ls -l "{remote}"'
    elif action == "mkdir":
        command = f'mkdir "{remote}"'
    else:
        raise RelayError("Choose upload, download, list, or mkdir.")
    output_path = destination if action in ("list", "mkdir", "upload") else destination.with_suffix(".log")
    argv = [openssh("sftp"), "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
            "-oClearAllForwardings=yes", "-b", "-"]
    if profile["secret"]:
        connection = json.loads(protect(profile["secret"], False))
        if "identity" not in connection:
            raise RelayError("This SSH profile opens an interactive terminal. Select Open SSH.")
        identity = ROOT / "SSHKeys" / connection["identity"]
        argv.extend(("-F", "NUL", "-oIdentitiesOnly=yes", "-oPreferredAuthentications=publickey",
                     "-oHostName=" + profile["target"], "-oUser=" + connection["username"],
                     "-P", str(connection["port"]), "-i", str(identity), "relay-sftp"))
    else:
        argv.append(profile["target"])
    try:
        with output_path.open("xb") as output:
            result = subprocess.run(
                argv,
                input=(command + "\n").encode("utf-8"), stdout=output, stderr=subprocess.STDOUT,
                timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        if result.returncode:
            raise RelayError("SFTP failed. Check the job log locally for details.")
    except FileNotFoundError as exc:
        raise RelayError("Install the Windows OpenSSH Client optional feature.") from exc
    finally:
        if action == "download" and destination.exists() and output_path.exists():
            if "result" in locals() and result.returncode == 0:
                output_path.unlink()
    return "SFTP completed"


def run(name, action, *, endpoint="", remote="", body=None, content_type=None, eleven=False, params=None,
        connector=None):
    TRANSFERS.mkdir(parents=True, exist_ok=True)
    with database() as db:
        profile = db.execute("SELECT * FROM profiles WHERE name = ?", (name,)).fetchone()
        if profile is None:
            raise RelayError("Profile does not exist.")
        job = uuid.uuid4().hex
        directory = TRANSFERS / job
        directory.mkdir()
        destination = directory / "result"
        db.execute("INSERT INTO jobs VALUES (?, ?, ?, datetime('now'), ?, ?)",
                   (job, name, action, "running", ""))
    try:
        if connector in ("Notion", "Dropbox"):
            if profile["service"] != connector:
                raise RelayError(f"Select a {connector} profile.")
            credential = json.loads(protect(profile["secret"], False))
            if connector == "Dropbox":
                from workspace_connections import dropbox_operation
                detail = dropbox_operation(credential, action, remote, body, params, destination)
            else:
                from notion_connection import operation

                def update(tokens):
                    encrypted = protect(json.dumps(tokens).encode(), True)
                    with database() as db:
                        db.execute("UPDATE profiles SET secret = ? WHERE name = ? AND secret = ?",
                                   (encrypted, name, profile["secret"]))

                detail = operation(credential, action, body, destination, update)
        elif eleven:
            if profile["service"] != "ElevenLabs":
                raise RelayError("Select an ElevenLabs profile.")
            from browser_login import eleven_action
            credential = json.loads(protect(profile["secret"], False))
            if not isinstance(credential, dict):
                raise RelayError("Reconnect this ElevenLabs profile with browser sign-in.")
            detail = eleven_action(credential, action, body, destination, params)
        elif profile["service"] == "SSH":
            detail = sftp(profile, action, remote, body, destination)
        else:
            detail = api(profile, action, endpoint, body, content_type, destination)
        status = "ok"
    except RelayError as exc:
        status, detail = "failed", str(exc)
    except (OSError, ValueError, KeyError, http.client.HTTPException, subprocess.TimeoutExpired):
        status, detail = "failed", "The connector failed or timed out."
    if status == "failed":
        destination.unlink(missing_ok=True)
    with database() as db:
        db.execute("UPDATE jobs SET status = ?, detail = ? WHERE id = ?", (status, detail, job))
    return {"job": job, "status": status, "detail": detail}


def main():
    sys.modules.setdefault("relay", sys.modules[__name__])
    parser = argparse.ArgumentParser(prog="relay", description="Run actions on your configured connections.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("desktop")
    sub.add_parser("profiles")
    sub.add_parser("activity")
    publish = sub.add_parser("web-publish", help="Serve a local website with the PegasusAI prompt panel")
    publish.add_argument("path", help="Site directory or HTML file")
    publish.add_argument("--port", type=int, default=0, help="Loopback port (default: choose an available port)")
    publish.add_argument("--no-browser", action="store_true")
    variable = sub.add_parser("variables", help="Save local values and substitute UUIDs in files")
    variable_commands = variable.add_subparsers(dest="variable_action", required=True)
    variable_commands.add_parser("create", help="Save an encrypted value and return its UUID").add_argument("name")
    variable_commands.add_parser("list", help="List variable names and UUIDs")
    variable_commands.add_parser("render", help="Substitute saved values for their UUIDs").add_argument("file")
    variable_commands.add_parser("redact", aliases=["encrypt"], help="Replace saved values with UUIDs").add_argument("file")
    ssh_add = sub.add_parser("ssh-add", help="Save the address, username, and password for an SSH connection")
    ssh_add.add_argument("name")
    ssh_add.add_argument("address", help="Server hostname or IP address")
    ssh_add.add_argument("username", help="SSH account name")
    ssh_add.add_argument("--port", type=int, default=22)
    ssh_password = sub.add_parser("ssh-password", help="Set or update the password on a direct SSH profile")
    ssh_password.add_argument("name", help="Saved SSH profile")
    ssh = sub.add_parser("ssh", help="Open an interactive SSH terminal")
    ssh.add_argument("name", help="Saved SSH profile")
    google = sub.add_parser("google", help="Sign in to Google in your browser")
    google.add_argument("connector", choices=GOOGLE_PROFILES)
    google.add_argument("--name", help="Choose a profile name (defaults to the connector)")
    google.add_argument("--scopes", help="Override the connector's default OAuth scopes")
    login = sub.add_parser("login", help="Sign in to a connected service")
    login.add_argument("provider", choices=("github", "elevenlabs", *WORKSPACE_PROVIDERS))
    login.add_argument("--name", help="Choose a profile name (defaults to the provider)")
    eleven = sub.add_parser("eleven", help="Run an ElevenLabs command using browser sign-in")
    eleven.add_argument("name", help="Saved ElevenLabs profile")
    eleven.add_argument("operation", nargs="+", help="Resource and operation, for example voices search")
    eleven.add_argument("--body", help="JSON input filename in Transfers")
    eleven.add_argument("--params", help="JSON filename in Transfers for required path or query parameters")
    notion = sub.add_parser("notion", help="List or call the tools available in your Notion workspace")
    notion.add_argument("name", help="Saved Notion profile")
    notion.add_argument("tool", nargs="?", default="list", help="Notion tool name (defaults to list)")
    notion.add_argument("--body", help="JSON arguments filename in Transfers")
    dropbox = sub.add_parser("dropbox", help="Run a Dropbox file operation")
    dropbox.add_argument("name", help="Saved Dropbox profile")
    dropbox.add_argument("operation", choices=("list", "upload", "download", "mkdir", "copy", "move"))
    dropbox.add_argument("remote", help="Absolute Dropbox path")
    dropbox.add_argument("--body", help="Input filename in Transfers for uploads")
    dropbox.add_argument("--to", help="Dropbox destination for copy or move")
    add = sub.add_parser("add", help="Set up a connection interactively")
    add.add_argument("service", choices=SERVICES)
    add.add_argument("name")
    add.add_argument("--target", default="")
    add.add_argument("--oauth-client")
    add.add_argument("--scopes")
    request = sub.add_parser("api", help="Run a provider HTTPS API call")
    request.add_argument("name")
    request.add_argument("method", choices=METHODS)
    request.add_argument("endpoint")
    request.add_argument("--body", help="Input filename in Transfers")
    request.add_argument("--content-type")
    file = sub.add_parser("sftp", help="Transfer and manage files on a configured SSH host")
    file.add_argument("name")
    file.add_argument("action", choices=("upload", "download", "list", "mkdir"))
    file.add_argument("remote")
    file.add_argument("--body", help="Input filename in Transfers for upload")
    args = parser.parse_args()
    try:
        if args.command == "web-publish":
            from web_publish import serve
            serve(args.path, args.port, not args.no_browser)
            return 0
        if args.command == "add" and args.service in TOKEN_PROVIDERS:
            if not sys.stdin.isatty():
                raise RelayError("Add the API token from an interactive terminal or the desktop app.")
            credential = getpass(f"{args.service} API token: ").strip()
            if not credential or any(c.isspace() for c in credential):
                raise RelayError("Enter a valid API token.")
            save_profile(args.name, args.service, credential=credential)
            print(json.dumps({"status": "ok"}))
            return 0
        if args.command == "desktop":
            from desktop import launch
            launch()
            return 0
        if args.command == "profiles":
            print(json.dumps(profiles()))
            return 0
        if args.command == "activity":
            print(json.dumps(jobs()))
            return 0
        if args.command == "variables":
            from variables import create, listing, substitute
            if args.variable_action == "create":
                result = create(args.name, read_secret())
            elif args.variable_action == "list":
                result = listing()
            else:
                result = substitute(args.file, "render" if args.variable_action == "render" else "redact")
            print(json.dumps(result))
            return 0
        if args.command == "ssh-add":
            ssh_password_profile(args.name, args.address, args.username, args.port, password=read_ssh_password())
            print(json.dumps({"status": "ok"}))
            return 0
        if args.command == "ssh-password":
            set_ssh_password(args.name, read_ssh_password())
            print(json.dumps({"status": "ok"}))
            return 0
        if args.command == "ssh":
            return ssh_terminal(args.name)
        if args.command == "google":
            service, target, defaults = GOOGLE_PROFILES[args.connector]
            name = args.name or args.connector
            if any(profile["name"] == name for profile in profiles()):
                raise RelayError("That profile name already exists. Choose another with --name or remove it in Relay.")
            credential = google_login(None, args.scopes or defaults)
            save_profile(name, service, target, credential)
            print(json.dumps({"status": "ok"}))
            return 0
        login_services = {"github": "GitHub", "elevenlabs": "ElevenLabs", **WORKSPACE_PROVIDERS}
        if args.command == "login" or (args.command == "add" and args.service in login_services.values()):
            from browser_login import sign_in
            if args.command == "login":
                name = args.name or args.provider
                service = login_services[args.provider]
            else:
                name, service = args.name, args.service
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", name):
                raise RelayError("Enter a valid profile name.")
            existing = next((profile for profile in profiles() if profile["name"] == name), None)
            reconnect_slack = existing and existing["service"] == service == "Slack"
            if existing and not reconnect_slack:
                raise RelayError("That profile name already exists. Choose another with --name or remove it in Relay.")
            if service == "Notion":
                from notion_connection import sign_in as notion_sign_in
                credential = notion_sign_in()
            elif service in ("Slack", "Dropbox"):
                from workspace_connections import sign_in as workspace_sign_in
                credential = workspace_sign_in(service)
            else:
                credential = sign_in(service, lambda code: print(
                    f"Enter {code} on https://github.com/login/device", file=sys.stderr, flush=True))
            if reconnect_slack:
                with database() as db:
                    db.execute("UPDATE profiles SET secret = ? WHERE name = ? AND service = 'Slack'",
                               (protect(json.dumps(credential).encode(), True), name))
            else:
                save_profile(name, service, credential=credential)
            print(json.dumps({"status": "ok"}))
            return 0
        if args.command == "add":
            credential = None
            if args.service in SCOPES or args.service == "Google APIs":
                credential = google_login(args.oauth_client, args.scopes or SCOPES.get(args.service, ""))
            save_profile(args.name, args.service, args.target, credential)
            print(json.dumps({"status": "ok"}))
            return 0
        if args.command == "api":
            result = run(args.name, args.method, endpoint=args.endpoint,
                         body=args.body, content_type=args.content_type)
        elif args.command == "eleven":
            result = run(args.name, " ".join(args.operation), body=args.body, eleven=True, params=args.params)
        elif args.command == "notion":
            result = run(args.name, args.tool, body=args.body, connector="Notion")
        elif args.command == "dropbox":
            result = run(args.name, args.operation, remote=args.remote, body=args.body,
                         params=args.to, connector="Dropbox")
        else:
            result = run(args.name, args.action, remote=args.remote, body=args.body)
        print(json.dumps({"job": result["job"], "status": result["status"]}))
        return 0 if result["status"] == "ok" else 1
    except RelayError as exc:
        print(json.dumps({"status": "failed", "detail": str(exc)}))
        return 1
    except (OSError, ValueError, KeyError, http.client.HTTPException, sqlite3.Error, subprocess.TimeoutExpired):
        print(json.dumps({"status": "failed", "detail": "Could not complete the operation."}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
