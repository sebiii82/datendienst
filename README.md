# HTC-Datendienst

Holt täglich die organischen Suchdaten (Google Search Console, Bing Webmaster) und die Website-Nutzung
(Google Analytics 4) aller HTC-Domains, speichert sie dauerhaft in PostgreSQL und stellt sie Claude
über einen MCP-Server zur Verfügung. Nur Lesezugriffe, keine laufenden Kosten.

```
Google / Bing  ──►  sync (täglich 06:00)  ──►  PostgreSQL  ──►  mcp (data.htc.at)  ──►  Claude
```

Drei Container: `db` (PostgreSQL 16), `sync` (Sammler), `mcp` (MCP-Server hinter Traefik).

---

## 1. Google: Dienstkonto anlegen (einmalig, ca. 10 Minuten)

1. <https://console.cloud.google.com> öffnen, oben **Projekt auswählen → Neues Projekt**,
   Name z. B. `htc-datendienst`.
2. **APIs & Dienste → Bibliothek**, nacheinander suchen und **Aktivieren**:
   - *Google Search Console API*
   - *Google Analytics Data API*
3. **IAM & Verwaltung → Dienstkonten → Dienstkonto erstellen**. Name `datendienst`,
   Rollen überspringen (braucht keine), **Fertig**.
4. Das neue Dienstkonto anklicken → **Schlüssel → Schlüssel hinzufügen → Neuen Schlüssel erstellen → JSON**.
   Die Datei wird heruntergeladen. **Sie ist ein Passwort**: nicht per Mail verschicken, nicht in Git.
5. Die E-Mail-Adresse des Dienstkontos kopieren (sieht aus wie
   `datendienst@htc-datendienst.iam.gserviceaccount.com`).

### Zugriff auf die Search Console geben

Für **jede** Property (stick.at, htc.at, scholaris.at, dtf-kaiser.at, namensstreifen.at, stickinsel.at,
stickmaschinen.org, stickerei-wien.at):

Search Console → Property wählen → **Einstellungen → Nutzer und Berechtigungen → Nutzer hinzufügen** →
E-Mail des Dienstkontos, Berechtigung **Eingeschränkt** → Hinzufügen.

### Zugriff auf Google Analytics geben

GA4 → **Verwaltung → Property → Property-Zugriffsverwaltung → + → Nutzer hinzufügen** →
E-Mail des Dienstkontos, Rolle **Betrachter**, Benachrichtigung abhaken → Hinzufügen.

## 2. Bing: API-Key holen

Bing Webmaster Tools → oben rechts **Einstellungen → API-Zugriff** → Bedingungen akzeptieren →
**API-Schlüssel generieren**. Ein Schlüssel gilt für alle Sites deines Kontos.
Unter **Websites** nachsehen, wie die Sites genau heißen (z. B. `https://www.stick.at/`), und so in
`BING_SITES` eintragen.

## 3. Subdomain

Beim Domain-Anbieter von htc.at einen DNS-Eintrag anlegen:
`data.htc.at` → **A** → `186.240.154.33` (und optional **AAAA** → `2a02:4780:79:cf0::1`).

## 4. Auf den VPS bringen

```bash
# Auf dem VPS
mkdir -p /opt/htc-datendienst && cd /opt/htc-datendienst
# Inhalt dieses Ordners hierher kopieren (z. B. mit scp oder per Git), dann:
mkdir -p secrets
# JSON-Schlüssel aus Schritt 1 nach secrets/service-account.json kopieren:
#   scp ~/Downloads/htc-datendienst-xxxx.json root@186.240.154.33:/opt/htc-datendienst/secrets/service-account.json
# Der Container läuft als Nutzer 10001: ihm die Datei geben, sonst niemandem
chown -R 10001 secrets && chmod 700 secrets && chmod 600 secrets/service-account.json

cp .env.example .env
nano .env
```

In `.env` eintragen:

- `POSTGRES_PASSWORD`: mit `openssl rand -hex 24` erzeugen
- `MCP_TOKEN`: mit `openssl rand -hex 32` erzeugen
- `BING_API_KEY`: aus Schritt 2
- `GSC_SITES`, `BING_SITES`, `GA4_PROPERTIES`: prüfen, sind schon vorausgefüllt

**Traefik-Werte** wie bei deinen anderen Diensten (Odoo-MCP, Home Assistant) übernehmen.
So findest du sie:

```bash
docker network ls                       # Name des Traefik-Netzwerks → TRAEFIK_NETWORK
docker inspect <traefik-container> | grep -iE "entrypoints|certresolver"
# oder in der docker-compose.yml eines bestehenden Dienstes bei den traefik-Labels nachsehen
```

Starten:

```bash
docker compose up -d --build
docker compose logs -f sync     # erster Abruf holt die Historie: GSC 16 Monate, GA4 ~14 Monate
```

Der erste Abruf dauert einige Minuten. Danach läuft er jeden Tag um `SYNC_HOUR` Uhr und holt
die letzten Tage neu (Google korrigiert frische Zahlen noch).

Prüfen:

```bash
curl https://data.htc.at/healthz                         # → ok
docker compose exec db psql -U datendienst -c "select source, target, status, rows, message from sync_log order by id desc limit 20;"
```

## 5. In Claude verbinden

claude.ai → **Einstellungen → Connectors → Benutzerdefinierten Connector hinzufügen**

- Name: `HTC Datendienst`
- URL: `https://data.htc.at/mcp/<MCP_TOKEN>`  (das Token aus der `.env`)

Die URL enthält das Token: wie ein Passwort behandeln. Wer sie kennt, kann die Suchdaten lesen
(nur lesen, nichts ändern). Zum Sperren ein neues `MCP_TOKEN` setzen und `docker compose up -d` ausführen.
Clients, die einen Header setzen können, verwenden stattdessen `https://data.htc.at/mcp` mit
`Authorization: Bearer <MCP_TOKEN>`.

## Betrieb auf Hostinger (Docker Manager)

Auf dem VPS läuft das Projekt `datendienst` aus `docker-compose.hostinger.yml`. Die Container laden den
Code beim Start aus diesem Repo (`CODE_REPO`, `CODE_REF`). **Update:** pushen, dann das Projekt im
Docker Manager neu starten.

- Datenbank-Passwort und MCP-Token erzeugt der Container `init` beim ersten Start selbst.
- In den Logs von `init` stehen die **Connector-URL** und die **Einrichtungsseite**
  (`https://datendienst.srv1997007.hstgr.cloud/setup/<token>`).
- Auf der Einrichtungsseite trägst du den Google-Dienstkonto-Schlüssel (JSON-Datei) und den
  Bing-API-Key ein. Sie werden im Volume `keys` gespeichert, nicht in Umgebungsvariablen
  (hPanel erlaubt dort nur 255 Zeichen pro Wert). Die Seite zeigt gespeicherte Schlüssel nie an.
  Innerhalb einer Minute nach dem Speichern startet der Abruf.

## Werkzeuge für Claude

| Werkzeug | Inhalt |
|---|---|
| `sources_overview` | Properties, Datenzeitraum, Status des letzten Abrufs |
| `search_performance` | Google: Klicks, Impressionen, CTR, Ø Position nach Tag/Woche/Monat/Site/Suchanfrage/Seite/Gerät/Land |
| `search_performance_change` | Google: Gewinner und Verlierer, Zeitraum gegen Vorzeitraum |
| `bing_performance` | Bing: Tageswerte; Suchanfragen und Seiten in Wochenblöcken |
| `bing_backlinks` | Bing: eingehende Links je Zielseite |
| `analytics_landing_pages` | GA4: Sitzungen, Schlüsselereignisse, Umsatz je Landingpage und Kanal |
| `analytics_key_events` | GA4: Schlüsselereignisse (z. B. Anfragen) je Ereignis, Landingpage, Kanal |

## Betrieb

```bash
docker compose exec sync python -m app.sync run                 # sofort aktualisieren
docker compose exec sync python -m app.sync run --only bing     # nur eine Quelle
docker compose exec sync python -m app.sync backfill            # alles neu holen
docker compose logs --tail 100 sync
```

Backup der Datenbank:

```bash
docker compose exec db pg_dump -U datendienst datendienst | gzip > backup-$(date +%F).sql.gz
```

## Gut zu wissen

- **Google-Verzögerung:** Search-Console-Daten kommen mit 2–3 Tagen Verzögerung. Ohne Enddatum
  endet jede Abfrage am letzten Tag mit Daten.
- **Zwei Arten von Google-Zahlen:** Nach Zeit und Site gruppiert sind es exakt die Summen der
  Search Console. Nach Suchanfrage, Seite, Gerät oder Land gruppiert fehlen die anonymisierten
  Suchanfragen, die Google nicht herausgibt. Die Summen sind dann etwas kleiner.
- **Historie wächst:** Google hält nur 16 Monate vor. Weil der Dienst täglich speichert, bleibt
  alles Ältere hier erhalten.
- **Bing** liefert Suchanfragen und Seiten in Wochenblöcken, nur die Tagessummen je Site sind tageweise.
  Die Positionswerte von Bing nach dem ersten Abruf einmal mit der Bing-Oberfläche vergleichen.
- **GA4-Schlüsselereignisse** sind die Ereignisse, die in GA4 als Schlüsselereignis markiert sind
  (Verwaltung → Ereignisse). Wenn Anfrageformular, Stick-Rechner oder Kontakt-Klicks dort noch nicht
  markiert sind, bleibt diese Auswertung leer.

## Test

```bash
pip install -r requirements.txt httpx
DATABASE_URL=postgresql://... python -m tests.test_end_to_end
```

Der Test legt die Tabellen in der angegebenen Datenbank an, spielt nachgebaute Antworten von
Google, Bing und GA4 ein und ruft alle Werkzeuge über HTTP ab. Nur gegen eine leere Testdatenbank laufen lassen.
