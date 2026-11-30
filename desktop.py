"""Native window for Relay profiles, actions, and job history."""

import os
from pathlib import Path
from queue import Empty, Queue
import sys
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from relay import (
    GOOGLE_PROFILES, METHODS, SCOPES, SERVICES, TOKEN_PROVIDERS, TRANSFERS, eleven_browser_profile, google_login, jobs,
    launch_console, profiles,
    remove_profile, run, save_profile, set_ssh_password, ssh_password_profile, ssh_terminal,
)
from browser_login import sign_in


BG = "#121817"
PANEL = "#1b2321"
LINE = "#34403b"
INK = "#f2f3eb"
MUTED = "#b0bdb6"
ACCENT = "#9cc9b8"
FONT = ("Segoe UI", 10)
ASSETS = Path(__file__).with_name("assets")
ICONS = ("ssh", "gmail", "googledrive", "google", "github", "elevenlabs", "slack", "notion", "dropbox")


def powershell_path(path):
    return "'" + str(path).replace("'", "''") + "'"


def assistant_prompt():
    executable = Path(sys.executable)
    if getattr(sys, "frozen", False):
        command = "& " + powershell_path(executable.with_name("relay.exe"))
    else:
        if executable.name.lower() == "pythonw.exe":
            executable = executable.with_name("python.exe")
        command = f"& {powershell_path(executable)} {powershell_path(Path(__file__).with_name('relay.py'))}"
    return f"""Use Relay on this Windows PC when I ask you to work with a connected account.

Run these in PowerShell to discover the installed commands and saved profile names:
{command} --help
{command} profiles

Relay capabilities:
- Google: Gmail, Drive, Calendar, Docs, Sheets, Slides, and other configured Google APIs. Use `api PROFILE METHOD /relative/api/path` with the provider's documented endpoints and the profile's granted permissions.
- GitHub: Use `api PROFILE METHOD /relative/api/path` for authorized REST and GraphQL operations.
- ElevenLabs: Use `eleven PROFILE RESOURCE OPERATION` for browser-connected profiles, for example `eleven elevenlabs voices search`. Use `--body FILE` for a JSON body and `--params FILE` for path or query parameters.
- Slack: Use `api PROFILE POST /api/METHOD` with the Slack Web API method and an optional JSON file.
- Notion: Use `notion PROFILE list` to discover tools, then `notion PROFILE TOOL --body FILE`.
- Dropbox: Use `dropbox PROFILE ACTION /remote/path` for list, upload, download, mkdir, copy, or move.
- Netlify, Cloudflare, Hugging Face, Supabase: Use `api PROFILE METHOD /relative/api/path` with the provider's documented endpoint.
- Web Publish: Use `web-publish PATH` to preview an HTML file or site directory locally with the PegasusAI prompt panel.
- SSH: Use `ssh PROFILE` to open an interactive shell with a password I preset in Relay. I verify new host fingerprints and set or update the saved password locally. Existing SFTP profiles can list, create directories, upload, and download via `sftp PROFILE ACTION /remote/path`.

Put request bodies or upload files in %LOCALAPPDATA%\\Relay\\Transfers and pass the filename with `--body`. For binary API requests, add `--content-type` if the endpoint requires it. Use `api --help`, `eleven --help`, or `sftp --help` to check the syntax.

Actions return a status and job ID. Results are saved locally under %LOCALAPPDATA%\\Relay\\Transfers\\<job-id>\\result. Use `activity` for job status and diagnostics. Read a result only when I ask you to inspect it.

I complete provider sign-in and consent in the browser. Use `google CONNECTOR` for Google or `login github` / `login elevenlabs` when I ask to connect an account. Never ask me to paste passwords, tokens, or keys into chat. Carry out only the actions I request, using the appropriate saved profile.

For file templates, use `variables list` to see labels and UUIDs. Use `variables redact FILE` to swap saved values for UUIDs before editing. Use `variables render FILE` only when I ask for a file with the real values. Rendered files contain plaintext. Avoid opening or sharing a rendered file unless I request it.
"""


def launch():
    root = tk.Tk()
    root.title("Relay")
    root.geometry("1130x760")
    root.minsize(880, 680)
    root.configure(bg=BG)
    results = Queue()
    icons = {}
    for service, icon in zip(SERVICES, ICONS):
        path = ASSETS / f"{icon}.png"
        if path.exists():
            icons[service] = tk.PhotoImage(file=path)

    def label(parent, text, size=10, color=INK, bg=BG, serif=False):
        return tk.Label(parent, text=text, fg=color, bg=bg,
                        font=("Georgia" if serif else "Segoe UI", size), anchor="w")

    def button(parent, text, command, primary=False):
        return tk.Button(parent, text=text, command=command, font=FONT, cursor="hand2",
                         bg=ACCENT if primary else PANEL, fg=BG if primary else INK,
                         activebackground=INK, activeforeground=BG, padx=14, pady=7,
                         relief="flat", borderwidth=0)

    def entry(parent, variable, secret=False):
        return tk.Entry(parent, textvariable=variable, font=FONT, bg=PANEL, fg=INK,
                        insertbackground=INK, relief="flat", highlightthickness=1,
                        highlightbackground=LINE, highlightcolor=ACCENT,
                        show="•" if secret else "")

    def background(task, done):
        def worker():
            try:
                value = task()
            except Exception as exc:
                from relay import RelayError
                value = str(exc) if isinstance(exc, RelayError) else "The operation failed. Check the connection and try again."
                results.put((messagebox.showerror, ("Relay", value)))
            else:
                results.put((done, (value,)))
        Thread(target=worker, daemon=True).start()

    def poll():
        try:
            while True:
                callback, args = results.get_nowait()
                callback(*args)
        except Empty:
            pass
        root.after(120, poll)

    def folder(path):
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(path)

    header = tk.Frame(root, bg=BG)
    header.pack(fill="x", padx=34, pady=(21, 14))
    label(header, "Relay", 20, serif=True).pack(side="left")
    button(header, "Open Transfers", lambda: folder(TRANSFERS)).pack(side="right")
    tk.Frame(root, bg=LINE, height=1).pack(fill="x")

    rail = tk.Frame(root, bg=PANEL, width=208)
    rail.pack(side="left", fill="y")
    rail.pack_propagate(False)
    main = tk.Frame(root, bg=BG)
    main.pack(side="right", expand=True, fill="both", padx=34, pady=24)
    label(rail, "CONNECTORS", 9, MUTED, PANEL).pack(fill="x", padx=20, pady=(25, 10))
    status = tk.StringVar(value="Select a connector to add a profile.")
    footer = tk.Frame(main, bg=BG)
    footer.pack(side="bottom", fill="x", pady=(9, 0))
    feedback = tk.Label(footer, textvariable=status, fg=ACCENT, bg=BG, font=FONT, anchor="w")
    feedback.pack(side="left", fill="x", expand=True)

    def copy_prompt():
        root.clipboard_clear()
        root.clipboard_append(assistant_prompt())
        status.set("AI prompt copied.")

    button(footer, "Copy AI prompt", copy_prompt).pack(side="right", padx=(8, 0))

    def open_web_publish():
        site = filedialog.askopenfilename(parent=root, title="Select a website entry file",
                                          filetypes=[("HTML", "*.html *.htm")])
        if site:
            background(lambda: launch_console("web-publish", site),
                       lambda _: status.set("Started Web Publish."))

    button(footer, "Web Publish", open_web_publish).pack(side="right", padx=(8, 0))

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("Treeview", background=PANEL, foreground=INK, fieldbackground=PANEL,
                    rowheight=35, borderwidth=0, font=FONT)
    style.configure("Treeview.Heading", background=BG, foreground=MUTED, borderwidth=0, font=FONT)
    style.map("Treeview", background=[("selected", "#345248")], foreground=[("selected", INK)])
    style.configure("TCombobox", fieldbackground=PANEL, foreground=INK, background=LINE)
    style.map("TCombobox", fieldbackground=[("readonly", PANEL)],
              foreground=[("readonly", INK)], selectbackground=[("readonly", PANEL)])

    def dialog(title):
        window = tk.Toplevel(root, bg=BG)
        window.title(title)
        window.transient(root)
        window.minsize(510, 160)
        window.resizable(True, False)
        content = tk.Frame(window, padx=24, pady=18, bg=BG)
        content.pack(fill="both", expand=True)
        label(content, title, 23, serif=True).pack(fill="x", pady=(0, 8))
        return window, content

    def field(content, title, value="", secret=False):
        label(content, title, 10, MUTED).pack(fill="x", pady=(10, 4))
        row = tk.Frame(content, bg=BG)
        row.pack(fill="x", ipady=2)
        variable = tk.StringVar(value=value)
        entry(row, variable, secret).pack(side="left", fill="x", expand=True, ipady=7)
        return variable

    def add_ssh():
        window, content = dialog("Connect SSH")
        name = field(content, "Profile name")
        address = field(content, "Server address")
        user = field(content, "SSH username")
        port = field(content, "SSH port", "22")
        password = field(content, "SSH password", secret=True)

        label(content, "Relay saves your password encrypted for this Windows account.", 9, MUTED).pack(fill="x", pady=(10, 0))

        def submit():
            profile_name = name.get().strip()
            host = address.get().strip()
            username = user.get().strip()
            saved_password = password.get()
            if not profile_name or not host or not username or not saved_password or not port.get().isdigit():
                messagebox.showerror("Relay", "Complete the SSH profile fields.", parent=window)
                return
            port_number = int(port.get())
            window.destroy()
            status.set(f"Preparing {profile_name}…")

            def task():
                ssh_password_profile(profile_name, host, username, port_number, password=saved_password)

            def completed(_):
                refresh()
                profile_table.selection_set(profile_name)
                open_ssh()

            background(task, completed)

        actions = tk.Frame(content, bg=BG)
        actions.pack(fill="x", pady=(18, 0))
        button(actions, "Save and open SSH", submit, True).pack(side="right")

    def add(service):
        if service == "SSH":
            add_ssh()
            return
        window, content = dialog(f"Connect {service}")
        is_google = service in SCOPES or service == "Google APIs"
        provider_login = service in ("GitHub", "ElevenLabs", "Slack", "Notion", "Dropbox")
        default_name = {"Gmail": "gmail", "Google Drive": "drive", "Google APIs": "calendar",
                        **{item: item.lower() for item in ("GitHub", "ElevenLabs", "Slack", "Notion", "Dropbox")}}
        name = field(content, "Profile name", default_name.get(service, ""))
        token_field = field(content, "API token", secret=True) if service in TOKEN_PROVIDERS else None
        target = field(content, "Google API hostname", "calendar.googleapis.com") if service == "Google APIs" else None
        scope_default = SCOPES.get(service, GOOGLE_PROFILES["calendar"][2])
        scopes = field(content, "OAuth scopes (space-separated)", scope_default) if is_google else None
        if service == "Google APIs":
            suggested = {host: scope for _, host, scope in GOOGLE_PROFILES.values() if host}
            previous = [scope_default]

            def update_scope(*_):
                next_scope = suggested.get(target.get().strip(), "")
                if scopes.get() == previous[0]:
                    scopes.set(next_scope)
                previous[0] = next_scope

            target.trace_add("write", update_scope)

        def submit():
            profile_name = name.get().strip()
            host = target.get().strip() if target else ""
            scope_text = scopes.get() if scopes else ""
            token = token_field.get().strip() if token_field else None
            if not profile_name or (is_google and not scope_text.strip()) or (
                token_field and (not token or any(c.isspace() for c in token))
            ):
                messagebox.showerror("Relay", "Complete the profile fields.", parent=window)
                return
            if any(profile["name"] == profile_name for profile in profiles()):
                messagebox.showerror("Relay", "Choose a profile name that is not already in use.", parent=window)
                return

            def task():
                saved = token
                if is_google:
                    saved = google_login(None, scope_text)
                elif service == "Notion":
                    from notion_connection import sign_in as notion_sign_in
                    saved = notion_sign_in()
                elif provider_login:
                    def show_code(code):
                        results.put((status.set, (f"Enter {code} on github.com/login/device",)))
                    saved = sign_in(service, show_code)
                save_profile(profile_name, service, host, saved)

            window.destroy()
            status.set(f"Connecting {profile_name}…")
            if service in ("Slack", "Dropbox"):
                background(lambda: launch_console("login", service.lower(), "--name", profile_name),
                           lambda _: status.set("Finish sign-in in the terminal, then click Refresh."))
                return

            def saved(_):
                status.set(f"Added {profile_name}.")
                refresh()
            background(task, saved)

        caption = "Sign in with Google" if is_google else f"Sign in with {service}" if provider_login else "Continue"
        button(content, caption, submit, True).pack(anchor="e", pady=(18, 0))

    for service in SERVICES:
        nav = tk.Button(rail, text=service, image=icons.get(service, ""), compound="left",
                        anchor="w", command=lambda service=service: add(service),
                        relief="flat", borderwidth=0, bg=PANEL, fg=INK, activebackground=LINE,
                        activeforeground=INK, cursor="hand2", font=FONT, padx=12, pady=9)
        nav.configure(pady=6)
        nav.pack(fill="x", padx=8)
    label(rail, "OpenSSH · Browser sign-in", 9, MUTED, PANEL).pack(side="bottom", padx=16, pady=18)

    label(main, "Connection workspace", 34, serif=True).pack(fill="x")
    label(main, "Manage server files and run actions across your accounts.", 11, MUTED).pack(fill="x", pady=(3, 22))
    profile_bar = tk.Frame(main, bg=BG)
    profile_bar.pack(fill="x", pady=(0, 8))
    label(profile_bar, "Profiles", 18, serif=True).pack(side="left")
    profile_table = ttk.Treeview(main, columns=("profile", "service", "target"), show="headings",
                                 height=4, selectmode="browse")
    for key, title, width in (("profile", "Profile", 160), ("service", "Connector", 135), ("target", "Destination", 225)):
        profile_table.heading(key, text=title, anchor="w")
        profile_table.column(key, width=width)
    profile_table.pack(fill="x")
    activity_bar = tk.Frame(main, bg=BG)
    activity_bar.pack(fill="x", pady=(23, 8))
    label(activity_bar, "Activity", 18, serif=True).pack(side="left")
    activity = ttk.Treeview(main, columns=("profile", "action", "status", "detail"),
                            show="headings", height=4, selectmode="browse")
    for key, title, width in (("profile", "Profile", 115), ("action", "Action", 85),
                              ("status", "Status", 75), ("detail", "Detail", 245)):
        activity.heading(key, text=title, anchor="w")
        activity.column(key, width=width)
    activity.pack(fill="both", expand=True)

    def refresh():
        profile_table.delete(*profile_table.get_children())
        for row in profiles():
            profile_table.insert("", "end", iid=row["name"], values=(row["name"], row["service"], row["target"]))
        activity.delete(*activity.get_children())
        for row in jobs():
            activity.insert("", "end", iid=row["id"],
                            values=(row["profile"], row["action"], row["status"], row["detail"]))

    def action():
        selection = profile_table.selection()
        if not selection:
            status.set("Select a profile to run an action.")
            return
        name, service, _ = profile_table.item(selection[0], "values")
        is_ssh = service == "SSH"
        is_eleven = service == "ElevenLabs" and eleven_browser_profile(name)
        is_notion = service == "Notion"
        is_dropbox = service == "Dropbox"
        window, content = dialog(f"Run action · {name}")
        values = {
            "SSH": ("list", "download", "upload", "mkdir"),
            "Dropbox": ("list", "download", "upload", "mkdir", "copy", "move"),
        }.get(service, METHODS)
        operation = tk.StringVar(value=values[0])
        if is_eleven:
            operation = field(content, "Resource and operation", "voices search")
            destination = None
        elif is_notion:
            operation = field(content, "Notion tool", "list")
            destination = None
        else:
            label(content, "Action" if is_ssh or is_dropbox else "HTTP method", 10, MUTED).pack(fill="x")
            ttk.Combobox(content, textvariable=operation, values=values, state="readonly").pack(fill="x", pady=4)
            destination = field(content, "Absolute remote path" if is_ssh or is_dropbox else "Relative API path",
                                "/" if is_ssh or is_dropbox else "/api/auth.test" if service == "Slack" else "")
            if service == "Slack":
                operation.set("POST")
        local = field(content, "Input filename in Transfers (for upload or request body)")
        parameters = field(content, "Parameters JSON filename in Transfers (optional)") if is_eleven else (
            field(content, "Destination path for Dropbox copy or move") if is_dropbox else None
        )
        mime = None if is_ssh or is_eleven or is_notion or is_dropbox else field(content, "Content type (optional)")

        def submit():
            verb = operation.get().strip()
            path = destination.get().strip() if destination else ""
            body = local.get().strip() or None
            params = (parameters.get().strip() or None) if parameters else None
            content_type = mime.get().strip() or None if mime else None
            window.destroy()
            status.set(f"Running {verb} on {name}…")

            def completed(result):
                status.set(f"{name} · {result['detail']}")
                refresh()
                activity.selection_set(result["job"])

            background(lambda: run(name, verb, endpoint=path, remote=path, body=body,
                                   content_type=content_type, eleven=is_eleven, params=params,
                                   connector=service if is_notion or is_dropbox else None), completed)

        button(content, "Run", submit, True).pack(anchor="e", pady=(18, 0))

    def open_result():
        selection = activity.selection()
        if selection:
            folder(TRANSFERS / selection[0])
        else:
            status.set("Select an activity entry to open its output folder.")

    def open_ssh():
        selection = profile_table.selection()
        if not selection or profile_table.item(selection[0], "values")[1] != "SSH":
            status.set("Select an SSH profile.")
            return
        name = selection[0]
        background(lambda: ssh_terminal(name, new_window=True),
                   lambda _: status.set(f"Opened SSH for {name}."))

    def open_selected(_):
        selection = profile_table.selection()
        if selection and profile_table.item(selection[0], "values")[1] == "SSH":
            open_ssh()
        else:
            action()

    def update_ssh_password():
        selection = profile_table.selection()
        if not selection or profile_table.item(selection[0], "values")[1] != "SSH":
            status.set("Select an SSH profile.")
            return
        name = selection[0]
        window, content = dialog(f"Set SSH password · {name}")
        password = field(content, "SSH password", secret=True)

        def submit():
            value = password.get()
            window.destroy()
            background(lambda: set_ssh_password(name, value),
                       lambda _: status.set(f"Saved SSH password for {name}."))

        button(content, "Save password", submit, True).pack(anchor="e", pady=(18, 0))

    def remove():
        selection = profile_table.selection()
        if not selection:
            status.set("Select a profile to remove.")
            return
        name = selection[0]
        if messagebox.askyesno("Remove profile", f"Remove the saved connection for {name}?", parent=root):
            remove_profile(name)
            refresh()
            status.set(f"Removed {name}.")

    button(profile_bar, "Run action", action, True).pack(side="right")
    button(profile_bar, "Open SSH", open_ssh).pack(side="right", padx=8)
    button(profile_bar, "Set SSH password", update_ssh_password).pack(side="right")
    button(profile_bar, "Remove profile", remove).pack(side="right", padx=8)
    button(activity_bar, "Open result folder", open_result).pack(side="right")
    button(activity_bar, "Refresh", refresh).pack(side="right", padx=8)
    profile_table.bind("<Double-1>", open_selected)
    activity.bind("<Double-1>", lambda _: open_result())
    refresh()
    poll()
    root.mainloop()
