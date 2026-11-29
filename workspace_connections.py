"""Use first-party desktop sign-in tools for Slack and Dropbox."""

import json
import os
import re
import subprocess
import sys
import time
import uuid

from browser_login import VENDOR
import relay


def helper(service, identity):
    slack = service == "Slack"
    binary = VENDOR / ("slack.exe" if slack else "dbxcli.exe")
    if not binary.is_file():
        raise relay.RelayError(f"The bundled {service} helper is missing.")
    directory = relay.ROOT / "ProviderProfiles" / identity
    directory.mkdir(parents=True, exist_ok=True)
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("DBXCLI_", "SLACK_"))}
    if slack:
        argv = [str(binary), "--config-dir", str(directory), "--skip-update", "--no-color"]
        credential_path = directory / "credentials.json"
        env.update(SLACK_DISABLE_TELEMETRY="true", SLACK_SKIP_UPDATE="true")
    else:
        argv = [str(binary)]
        credential_path = directory / "dropbox.json"
        env["DBXCLI_AUTH_FILE"] = str(credential_path)
    return argv, dict(cwd=directory, env=env), credential_path


def sign_in(service):
    if not sys.stdin.isatty():
        raise relay.RelayError(f"Sign in to {service} from an interactive terminal or the desktop app.")
    identity = uuid.uuid4().hex
    argv, options, path = helper(service, identity)
    command = ["auth", "login"] if service == "Slack" else ["login"]
    if subprocess.run([*argv, *command], **options, timeout=360).returncode or not path.is_file():
        raise relay.RelayError(f"{service} sign-in did not complete.")
    if not json.loads(path.read_bytes()):
        raise relay.RelayError(f"{service} did not save a signed-in account.")
    return {"browser": identity}


def slack_token(credential):
    _, _, path = helper("Slack", credential["browser"])
    try:
        auth, = json.loads(path.read_bytes()).values()
        if auth.get("exp") and auth["exp"] <= time.time():
            raise relay.RelayError("Slack authorization expired. Use login slack --name PROFILE in an interactive terminal.")
        if not auth["token"] or auth.get("api_host") not in (None, "", "https://slack.com"):
            raise relay.RelayError("This profile requires a standard Slack workspace connection.")
        return auth["token"]
    except (FileNotFoundError, KeyError, TypeError, ValueError) as exc:
        raise relay.RelayError("Reconnect this Slack profile.") from exc


def dropbox_operation(credential, action, remote, body, params, destination):
    if not remote.startswith("/") or any(ord(c) < 32 for c in remote):
        raise relay.RelayError("Enter an absolute Dropbox path beginning with /.")
    argv, options, path = helper("Dropbox", credential["browser"])
    if not path.is_file():
        raise relay.RelayError("Reconnect this Dropbox profile.")
    if action == "download":
        args = ["get", remote, "-"]
    elif action == "upload":
        args = ["put", str(relay.transfer_file(body)), remote, "--if-exists", "fail", "--output", "json"]
    elif action == "list":
        args = ["ls", remote, "--output", "json"]
    elif action == "mkdir":
        args = ["mkdir", remote, "--output", "json"]
    elif action in ("copy", "move"):
        if not params or not params.startswith("/") or any(ord(c) < 32 for c in params):
            raise relay.RelayError("Enter an absolute destination path for copy or move.")
        args = ["cp" if action == "copy" else "mv", remote, params, "--if-exists", "fail", "--output", "json"]
    else:
        raise relay.RelayError("Choose list, upload, download, mkdir, copy, or move.")
    with destination.open("xb") as output:
        result = subprocess.run([*argv, *args], **options, stdin=subprocess.DEVNULL, stdout=output,
                                stderr=subprocess.DEVNULL, timeout=300)
    if result.returncode:
        raise relay.RelayError("Dropbox rejected the operation. Check the path and account permissions.")
    return "Dropbox completed"


def valid_slack_path(path):
    return re.fullmatch(r"/api/[A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z][A-Za-z0-9]*)+", path)
