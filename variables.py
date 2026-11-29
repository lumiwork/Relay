"""Store local values and substitute saved UUIDs in UTF-8 files."""

import re
import sqlite3
import uuid

import relay


UUID = rb"(?<![0-9a-f])(?:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})(?![0-9a-f])"
PLACEHOLDERS = re.compile(UUID, re.IGNORECASE)


def create(name, value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", name):
        raise relay.RelayError("Use a variable name with letters, numbers, dots, dashes or underscores.")
    data = value.encode("utf-8")
    if not data or b"\x00" in data:
        raise relay.RelayError("Enter a nonempty text value.")
    key = str(uuid.uuid4())
    encrypted = relay.protect(data, True)
    try:
        with relay.database() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT uuid, secret FROM variables").fetchall()
            for row in rows:
                if relay.protect(row["secret"], False) == data:
                    raise relay.RelayError("That value already has a UUID.")
                if row["uuid"].encode() == data.lower():
                    raise relay.RelayError("A variable value cannot equal an existing Relay UUID.")
            db.execute("INSERT INTO variables VALUES (?, ?, ?)", (key, name, encrypted))
    except sqlite3.IntegrityError as exc:
        raise relay.RelayError("That variable name already exists.") from exc
    return {"name": name, "uuid": key}


def listing():
    with relay.database() as db:
        return [dict(row) for row in db.execute("SELECT name, uuid FROM variables ORDER BY name")]


def substitute(name, mode):
    content = relay.transfer_file(name).read_bytes()
    try:
        content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise relay.RelayError("Variables require a UTF-8 text file.") from exc
    if b"\x00" in content:
        raise relay.RelayError("Variables require a UTF-8 text file.")
    with relay.database() as db:
        rows = db.execute("SELECT uuid, secret FROM variables").fetchall()
    count = 0
    if mode == "render":
        secrets = {row["uuid"].encode(): row["secret"] for row in rows}
        values = {}

        def replace(match):
            nonlocal count
            key = match[0].lower()
            if key not in secrets:
                return match[0]
            if key not in values:
                values[key] = relay.protect(secrets[key], False)
            count += 1
            return values[key]

        output = PLACEHOLDERS.sub(replace, content)
    else:
        known = {row["uuid"].encode() for row in rows}
        values = {relay.protect(row["secret"], False): row["uuid"].encode() for row in rows}
        matches = b"|".join(re.escape(value) for value in sorted(values, key=len, reverse=True))
        pattern = re.compile(rb"(?P<uuid>(?i:" + UUID + rb"))|(?P<value>" + matches + rb")") if matches else None

        def redact(match):
            nonlocal count
            value = match[0]
            if match.lastgroup == "uuid" and value.lower() not in known and value not in values:
                return value
            if value.lower() in known and match.lastgroup == "uuid":
                return value
            count += 1
            return values[value]

        output = pattern.sub(redact, content) if pattern else content

    job = uuid.uuid4().hex
    directory = relay.TRANSFERS / job
    directory.mkdir()
    result = directory / "result"
    try:
        with result.open("xb") as stream:
            stream.write(output)
        with relay.database() as db:
            db.execute("INSERT INTO jobs VALUES (?, ?, ?, datetime('now'), ?, ?)",
                       (job, "local", f"variables {mode}", "ok", f"{count} replacements"))
    except (OSError, sqlite3.Error):
        result.unlink(missing_ok=True)
        directory.rmdir()
        raise
    return {"job": job, "status": "ok", "replacements": count}
