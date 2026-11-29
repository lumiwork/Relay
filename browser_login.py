"""Browser sign-in and API calls through the providers' official Windows CLIs."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Timer
import uuid

from relay import ROOT, RelayError, transfer_file


VENDOR = Path(__file__).with_name("vendor")
if getattr(sys, "frozen", False) and not VENDOR.is_dir():
    VENDOR = Path(sys.executable).with_name("vendor")
ELEVEN_RESOURCES = frozenset("""
    agents assets audio-effects audio-isolation audio-native dubbing flows forced-alignment
    history models music pronunciation-dictionaries samples speech-to-speech speech-to-text
    studio text-to-dialogue text-to-sound-effects text-to-speech text-to-voice usage voices
""".split())


def helper(service, args, *, identity=""):
    github = service == "GitHub"
    binary = VENDOR / ("gh.exe" if github else "elevenlabs.exe")
    if not binary.is_file():
        raise RelayError("Extract the complete Relay ZIP, including its vendor folder.")
    prefixes = ("GH_", "GITHUB_", "ELEVENLABS_")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(prefixes)}
    if github:
        env.update(GH_CONFIG_DIR=str(ROOT / "GitHub" / identity), GH_PROMPT_DISABLED="1")
    else:
        env.update(ELEVENLABS_PROFILE=identity, ELEVENLABS_TELEMETRY="off")
    return [str(binary), *args], dict(
        cwd=ROOT, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def sign_in(service, show_code=None):
    identity = uuid.uuid4().hex
    ROOT.mkdir(parents=True, exist_ok=True)
    if service == "GitHub":
        args = ["auth", "login", "--hostname", "github.com", "--web", "--git-protocol", "https"]
    else:
        args = ["auth", "login", "--scheme", "OAuth"]
    argv, options = helper(service, args, identity=identity)
    with subprocess.Popen(argv, **options, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace") as proc:
        deadline = Timer(360, proc.kill)
        deadline.daemon = True
        deadline.start()
        try:
            for line in proc.stdout:
                if service == "GitHub" and show_code:
                    code = re.search(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b", line)
                    if code:
                        show_code(code.group())
            if proc.wait() != 0:
                raise RelayError(f"{service} sign-in did not complete.")
        finally:
            deadline.cancel()
    if service == "GitHub":
        argv, options = helper(service, ["api", "--hostname", "github.com", "user", "--jq", ".login"],
                               identity=identity)
        result = subprocess.run(argv, **options, capture_output=True, timeout=25, text=True)
        login = result.stdout.strip()
        if result.returncode or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", login):
            raise RelayError("GitHub did not confirm the signed-in account.")
        return {"browser": identity, "login": login}
    argv, options = helper(service, ["auth", "status", "--format", "json"], identity=identity)
    result = subprocess.run(argv, **options, capture_output=True, timeout=25)
    try:
        signed_in = any(item["scheme"] == "OAuth" and item["logged_in"]
                        for item in json.loads(result.stdout)["schemes"])
    except (TypeError, KeyError, ValueError):
        signed_in = False
    if result.returncode or not signed_in:
        raise RelayError("ElevenLabs did not confirm the browser sign-in.")
    return {"browser": identity}


def github_token(credential):
    argv, options = helper("GitHub", ["auth", "token", "--hostname", "github.com",
                                     "--user", credential["login"]], identity=credential["browser"])
    result = subprocess.run(argv, **options, capture_output=True, timeout=25, text=True)
    token = result.stdout.strip()
    if result.returncode or not token:
        raise RelayError("Reconnect this GitHub profile in the desktop app.")
    return token


def eleven_action(credential, action, body, destination, params=None):
    parts = action.split()
    if (not 2 <= len(parts) <= 4 or parts[0] not in ELEVEN_RESOURCES
            or any(not re.fullmatch(r"[a-z][a-z0-9-]*", part) for part in parts)):
        raise RelayError("Enter an ElevenLabs resource and operation, such as voices search.")
    argv, options = helper("ElevenLabs", [*parts, "--format", "raw"], identity=credential["browser"])
    if params:
        source = transfer_file(params)
        if source.stat().st_size > 8_000:
            raise RelayError("ElevenLabs parameters must be a JSON object under 8 KB.")
        values = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(values, dict):
            raise RelayError("ElevenLabs parameters must be a JSON object.")
        argv.extend(("--params", json.dumps(values, separators=(",", ":"))))
    if body:
        argv.extend(("--json", "-"))
    with destination.open("xb") as output:
        if body:
            with transfer_file(body).open("rb") as source:
                result = subprocess.run(argv, **options, stdin=source, stdout=output,
                                        stderr=subprocess.DEVNULL, timeout=300)
        else:
            result = subprocess.run(argv, **options, stdin=subprocess.DEVNULL, stdout=output,
                                    stderr=subprocess.DEVNULL, timeout=300)
    if result.returncode:
        raise RelayError("ElevenLabs rejected the operation. Check the command and workspace permissions.")
    return "ElevenLabs completed"
