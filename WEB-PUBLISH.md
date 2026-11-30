# Web Publish und Hosting-Connectoren

## Lokale Web-Vorschau

Starten Sie Relay Desktop und klicken Sie unten auf **Web Publish**. Wählen Sie die HTML-Einstiegsdatei der Website. Alternativ starten Sie die Vorschau mit PowerShell:

```powershell
.\relay.exe web-publish 'C:\Pfad\zu\meiner-website'
.\relay.exe web-publish 'C:\Pfad\zu\index.html' --port 8765
```

Ein Ordner braucht eine `index.html`. Relay liefert die HTML-Datei und ihre statischen Ressourcen direkt aus dem Website-Ordner aus. Die Vorschau öffnet sich im Standardbrowser. Der Server ist über `127.0.0.1` auf demselben PC erreichbar und endet mit **Strg+C**. Verwenden Sie als Website-Ordner die gebaute Ausgabe Ihrer Website, beispielsweise `dist`.

Unten rechts öffnet **Edit with PegasusAI** den Prompt-Dialog. **Send prompt** sendet JSON mit dem Feld `prompt` an `POST /api/prompt`. Die Antwort enthält den Text, den der Dialog direkt anzeigt. `GET /api/prompt` liefert den zuletzt angenommenen Prompt für die laufende Vorschau. Die Schreibroute akzeptiert nur Anfragen aus der aktuellen lokalen Vorschau mit dem zugehörigen Sitzungstoken. Der Prompt bleibt bis zum Neustart im Arbeitsspeicher. Er wird als Text angezeigt und löst keine Codeänderung oder KI-Ausführung aus. Die eingebettete Website läuft isoliert. Browserfunktionen wie Same-Origin-Fetch können sich in der Vorschau anders verhalten.

## Hosting-Connectoren einrichten

Wählen Sie in Relay Desktop den Anbieter und geben Sie ein API-Token ein. In der CLI erfolgt die Eingabe ohne Anzeige:

```powershell
.\relay.exe add Netlify netlify
.\relay.exe add Cloudflare cloudflare
.\relay.exe add 'Hugging Face' huggingface
.\relay.exe add Supabase supabase
```

Relay speichert API-Tokens verschlüsselt für das lokale Windows-Konto. Erstellen Sie die Tokens beim jeweiligen Anbieter mit den Berechtigungen für die gewünschte Aktion.

| Anbieter | Beispiel | Dokumentation |
| --- | --- | --- |
| Netlify | `relay.exe api netlify GET /api/v1/sites` | [Netlify API](https://docs.netlify.com/api-and-cli-guides/api-guides/get-started-with-api/) |
| Cloudflare | `relay.exe api cloudflare GET /client/v4/accounts` | [Cloudflare API](https://developers.cloudflare.com/fundamentals/api/how-to/make-api-calls/) |
| Hugging Face | `relay.exe api huggingface GET /api/whoami-v2` | [Hugging Face Hub API](https://huggingface.co/docs/hub/api) |
| Supabase | `relay.exe api supabase GET /v1/projects` | [Supabase Management API](https://supabase.com/docs/reference/api/introduction) |

Platzieren Sie JSON- oder Binärdateien in `%LOCALAPPDATA%\Relay\Transfers` und geben Sie ihren Dateinamen mit `--body` an. Antworten liegen in `Transfers\<job-id>\result`.

## Website öffentlich auf Netlify bereitstellen

Erstellen Sie ein ZIP des fertigen Website-Inhalts, mit `index.html` direkt im ZIP-Wurzelverzeichnis. Legen Sie das ZIP in den Transfers-Ordner. Wählen Sie eine bestehende Netlify-Site und ersetzen Sie `SITE_ID`:

```powershell
.\relay.exe api netlify POST '/api/v1/sites/SITE_ID/deploys' --body site.zip --content-type application/zip
```

Der Deploy enthält die Dateien aus dem ZIP. PegasusAI-Prompt-Panel und lokaler Endpoint gehören zum separat laufenden Relay-Vorschauserver.
