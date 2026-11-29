# Relay

Relay is a Windows CLI and desktop application for interactive SSH sessions and operations on Google Workspace, GitHub, and ElevenLabs accounts.
It is mainly used for another work in progress application named Pegasus AI©.
Feel free to use in any case

## Requirements

- Windows with Python 3 and Tk for running from source.
- Windows OpenSSH Client for legacy SFTP profiles.
- The official [GitHub CLI](https://github.com/cli/cli/releases) and [ElevenLabs CLI](https://github.com/elevenlabs/cli/releases) Windows binaries for those connectors. Place them in `vendor/` as `gh.exe` and `elevenlabs.exe`. Place the official [PuTTY Plink](https://www.chiark.greenend.org.uk/~sgtatham/putty/latest.html) binary in the same folder as `plink.exe`.

## Run from source

```powershell
python relay.py --help
python relay.py desktop
python relay.py profiles
```

### SSH

```powershell
python relay.py ssh-add my-server server.example.com myuser --port 22
python relay.py ssh my-server
```

Enter your password when `ssh-add` prompts for it. Relay encrypts it for your Windows account and uses it when opening the interactive shell. Verify the server fingerprint before accepting it on the first connection. For an existing direct profile, run `python relay.py ssh-password my-server` or click **Set SSH password** in the desktop app. Type `exit` to disconnect.

### Google

In your own Google Cloud project, enable the APIs you intend to use and configure the OAuth consent screen. Create a **Desktop app** OAuth client. Save the downloaded JSON beside `relay.py` as `relay_google_client.json`. For a built EXE, place the file beside `relay.exe`. This file is ignored by Git.

```powershell
python relay.py google gmail
python relay.py google drive
```

Choose your account and review the permissions in your browser. The CLI also supports `calendar`, `docs`, `sheets`, and `slides`. See [Google's desktop OAuth guide](https://developers.google.com/identity/protocols/oauth2/native-app).

### GitHub and ElevenLabs

```powershell
python relay.py login github
python relay.py login elevenlabs
```

GitHub displays a one-time code for its authorization page. ElevenLabs opens its sign-in page and lets you choose a workspace. Features depend on the permissions granted and the workspace plan.

### Run operations

```powershell
python relay.py api drive GET '/drive/v3/files/FILE_ID?alt=media'
python relay.py api github GET '/user/repos'
python relay.py eleven elevenlabs voices search
python relay.py activity
```

Actions return a job ID and status. Results are saved under `%LOCALAPPDATA%/Relay/Transfers/<job-id>/result`. Place request bodies in the Transfers folder and pass the filename with `--body`.

## Use Relay with an AI

Open the desktop app with `.\relay.exe desktop` or `python relay.py desktop`. Click **Copy AI prompt** at the bottom and paste the result into an assistant with local terminal access. The button fills in the CLI path for your installation.

You can also copy this template and replace the example path:

```text
Use Relay on my Windows PC for the tasks I request. In PowerShell, start by running:
& 'C:\path\to\relay.exe' --help
& 'C:\path\to\relay.exe' profiles

Use only the saved profile and permissions needed for the task.
- Google Workspace and GitHub: use api PROFILE METHOD /relative/api/path.
- ElevenLabs: use eleven PROFILE RESOURCE OPERATION. Use --body FILE for JSON
  input and --params FILE for path or query parameters.
- SSH: use ssh PROFILE to open an interactive OpenSSH shell. I verify new host fingerprints and
  preset the password in Relay before connecting. Existing SFTP profiles support list,
  mkdir, upload, and download.

Place input files in %LOCALAPPDATA%\Relay\Transfers. API actions return a job
ID and status. Use activity to check jobs. Results are saved locally in
Transfers\<job-id>\result. Read a result only when I ask you to inspect it.

I complete browser sign-in and consent. Keep passwords, tokens, and keys out of chat.
```


## Build one Windows executable

Populate `vendor/` with the three official helper executables. In PowerShell, run:

```powershell
python -m pip install pyinstaller
python -m PyInstaller --onefile --console --name relay --add-data 'assets;assets' --add-data 'vendor;vendor' relay.py
.\dist\relay.exe --help
```

The command produces `dist/relay.exe`. Run `relay.exe desktop` to open the desktop interface. The build reads Google OAuth configuration from a separate file supplied by the user.

## Third-party assets

Connector logos are sourced from [Simple Icons](https://simpleicons.org/). The licenses for the optional vendor CLI binaries are in `vendor/`.
