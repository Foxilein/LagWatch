<p align="center">
  <img src="lagwatch/static/logo.svg" width="70" height="70" alt="">
</p>

<h1 align="center">LagWatch</h1>

<p align="center">Selbst gehostete Netzwerküberwachung für Gaming, Cloud Gaming, PS Remote Play und Streaming.</p>

<p align="center"><a href="README.md">English</a> · <a href="CHANGELOG.md">Änderungen</a> · <a href="ROADMAP.md">Roadmap</a></p>

LagWatch misst kontinuierlich die Netzwerkverbindung von deinem Server zu den von dir gewählten Zielen. Im Dashboard siehst du, wann die Latenz ansteigt, Pakete verloren gehen oder ein Ziel zeitweise nicht antwortet. LagWatch läuft unter Linux mit Python, FastAPI und SQLite. Die Benutzeroberfläche und Messdaten werden von deinem eigenen Rechner bereitgestellt.

## Funktionen

- Überwache deinen Router, einen Spielserver oder andere erlaubte ICMP-Ziele. Stelle für jedes Ziel ein Intervall zwischen 1 und 300 Sekunden ein.
- Verfolge Latenz, Jitter und Paketverlust live und nutze interaktive Diagramme und Zeitfilter für den Verlauf.
- Lass das Standard-Gateway erkennen und füge es im Dashboard als Ziel hinzu.
- Untersuche protokollierte Ausfälle und exportiere Rohmessdaten als CSV.
- Teste bei Bedarf die HTTP-Verbindung von deinem Smartphone, Tablet oder Rechner zu LagWatch. Die Ergebnisse bleiben von den ICMP-Messungen des Servers getrennt.
- Wechsle zwischen Deutsch und Englisch und zwischen hellem und dunklem Design.

LagWatch benötigt kein Benutzerkonto und sendet keine Telemetrie. Im normalen Betrieb stammen alle Messwerte aus echten Messungen zu deinen konfigurierten Zielen.

## Installation mit Docker Compose

Verwende Debian, Raspberry Pi OS oder einen anderen Linux-Host mit 64 Bit. Bei CasaOS nutzt du den Linux-Rechner, auf dem CasaOS läuft. Der Befehl `uname -m` sollte `x86_64` oder `aarch64` ausgeben. Auf einem Raspberry Pi mit 32-Bit-Betriebssystem brauchst du für diesen Container ein 64-Bit-System.

1. Installiere Git, falls es noch fehlt.

   ```sh
   sudo apt update
   sudo apt install git
   ```

2. Prüfe Docker und das Compose-Plugin. Führe die Befehle bei CasaOS in einem Terminal auf dem CasaOS-Host aus, beispielsweise per SSH. Falls dein Benutzer erhöhte Rechte für Docker braucht, verwende in dieser Anleitung `sudo docker`.

   ```sh
   docker version
   docker compose version
   ```

   Folgt bei einem der Befehle eine Meldung, dass er nicht gefunden wurde, installiere Docker mit dem Compose-Plugin anhand der Anleitung für dein System. [Docker Engine für Debian](https://docs.docker.com/engine/install/debian/) · [Docker Engine für Raspberry Pi OS](https://docs.docker.com/engine/install/raspberry-pi-os/)

3. Lade LagWatch herunter, baue das Image und starte den Dienst.

   ```sh
   git clone https://github.com/Foxilein/LagWatch.git
   cd LagWatch
   docker compose up --build -d --wait
   docker compose ps
   ```

4. Öffne auf dem Host `http://127.0.0.1:8765`. Bei einem Server ohne Desktop richte von deinem eigenen Rechner aus den folgenden SSH-Tunnel ein und öffne danach dieselbe Adresse. Ersetze `USER` und `SERVER` durch deinen SSH-Benutzernamen und die LAN-Adresse des Servers.

   ```sh
   ssh -N -L 8765:127.0.0.1:8765 USER@SERVER
   ```

5. Füge das gefundene Standard-Gateway hinzu oder lege ein Ziel mit IP-Adresse oder Hostnamen und dem gewünschten Intervall an. Sobald die erste Messung abgeschlossen ist, erscheint ihr Ergebnis. Du kannst weitere Ziele hinzufügen.

Der Container nutzt das Linux-Hostnetzwerk, damit die Gateway-Erkennung die Netzwerkrouten des Servers sieht. Standardmäßig ist das Dashboard nur über Loopback erreichbar. Die Daten bleiben in einem benannten Docker-Volume gespeichert. Der Container läuft als eigener Benutzer ohne Root-Rechte. Nur das Ping-Programm erhält die für ICMP auf restriktiven Hosts nötige Capability. Docker baut das Image für die Architektur des Hosts. Für den ersten Build werden das Basis-Image und die Paketabhängigkeiten heruntergeladen. Die Anleitung verwendet die reguläre Docker Engine unter Linux. Bei Rootless Docker hängt Ping im Hostnetzwerk zusätzlich von der Freigabe unprivilegierter Ping-Sockets auf dem Linux-Host ab.

### Optionaler Zugriff im LAN

Wenn vertrauenswürdige Geräte direkt auf LagWatch zugreifen sollen, ermittle mit `ip -4 addr show` die LAN-IPv4-Adresse des Servers. Lege neben `compose.yaml` eine Datei namens `.env` an und trage in `LAGWATCH_HOST` die tatsächliche LAN-Adresse ein.

```dotenv
LAGWATCH_HOST=192.168.1.20
LAGWATCH_PORT=8765
```

Führe `docker compose up -d --wait` aus und öffne auf einem Gerät im LAN `http://192.168.1.20:8765`. Beschränke den Zugriff in deiner Firewall auf vertrauenswürdige Geräte oder Subnetze. In CasaOS kannst du die Adresse als Lesezeichen oder Dashboard-Verknüpfung verwenden. Lass die Portweiterleitung im Router deaktiviert. Dashboard und Konfigurations-API haben keine Anmeldung. Falls du einen lokalen DNS-Alias verwendest, trage ihn in derselben Datei unter `LAGWATCH_TRUSTED_HOSTS` ein.

### Betrieb und Updates

| Aufgabe | Befehl |
| --- | --- |
| Status prüfen | `docker compose ps` |
| Logs verfolgen | `docker compose logs -f lagwatch` |
| Neu starten | `docker compose restart lagwatch` |
| Stoppen und Messdaten behalten | `docker compose down` |
| Nach Sichtung der Änderungen aktualisieren | `git pull --ff-only`, dann `docker compose up -d --build --wait` |

Behalte beim Aktualisieren den Compose-Projektnamen und das Volume bei. `docker compose down --volumes` löscht die Datenbank. Einzelne Rohmesswerte lassen sich als CSV exportieren. Für eine wiederherstellbare Kopie der gesamten Datenbank eignet sich ein SQLite-Backup. Die folgenden Befehle erstellen ein Backup im laufenden Betrieb und speichern es auf dem Host.

```sh
docker compose exec -T lagwatch python -c '
import os, sqlite3
with sqlite3.connect(os.environ["LAGWATCH_DB"]) as source, sqlite3.connect("/data/backup.sqlite3") as backup:
    source.backup(backup)
'
docker compose cp lagwatch:/data/backup.sqlite3 ./lagwatch-backup.sqlite3
docker compose exec -T lagwatch rm /data/backup.sqlite3
```

## Installation ohne Docker

Verwende Python ab Version 3.11 unter Linux. Starte LagWatch als normaler Benutzer. Dieser muss `ping` ausführen und in das Verzeichnis der Datenbank schreiben dürfen.

```sh
sudo apt update
sudo apt install git python3 python3-venv iputils-ping
git clone https://github.com/Foxilein/LagWatch.git
cd LagWatch
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m lagwatch
```

Öffne `http://127.0.0.1:8765`. Für kontinuierliche Messungen muss der Prozess laufen. Für einen automatischen Start beim Systemstart kannst du die Compose-Installation nutzen oder einen systemd-Benutzerdienst mit demselben Befehl und Arbeitsverzeichnis einrichten.

| Variable | Standard | Wirkung |
| --- | --- | --- |
| `LAGWATCH_HOST` | `127.0.0.1` | HTTP-Bind-Adresse. Nur für beabsichtigten Netzwerkzugriff ändern. |
| `LAGWATCH_PORT` | `8765` | HTTP-Port. |
| `LAGWATCH_DB` | `data/lagwatch.sqlite3` | Datenbankdatei bei nativer Installation. Compose verwendet `/data/lagwatch.sqlite3` im persistenten Volume. |
| `LAGWATCH_RETENTION_DAYS` | `30` | Speicherdauer des Messverlaufs zwischen 1 und 365 Tagen. |
| `LAGWATCH_TRUSTED_HOSTS` | leer | Kommagetrennte DNS-Aliasse für den HTTP-Host-Header. `localhost` und IP-Adressen sind standardmäßig zulässig. |

Bei einer nativen Installation setzt du die Variablen in der Umgebung des Prozesses. Beispielsweise ändert `LAGWATCH_PORT=8766 python -m lagwatch` den Dashboard-Port für diesen Start. Verwende pro Datenbank einen einzigen LagWatch-Prozess, damit Messungen nicht doppelt geplant werden.

## Messwerte verstehen

- **Latenz** ist die ICMP-Rundlaufzeit in Millisekunden vom LagWatch-Server zum Messziel.
- **Jitter** ist der Mittelwert der absoluten Rundlaufzeitänderungen zwischen unmittelbar aufeinanderfolgenden erfolgreichen Messungen.
- **Paketverlust** ist der Anteil der Messungen mit Zeitüberschreitung. Lokale Messfehler, etwa ein fehlendes Ping-Programm, werden getrennt erfasst.
- **Ausfälle** werden nach drei aufeinanderfolgenden Zeitüberschreitungen erfasst. Ihr Beginn ist die erste Zeitüberschreitung. Sie enden bei Wiederherstellung der Verbindung oder wenn die Überwachung des Ziels endet. Sie beschreiben die Erreichbarkeit aus Sicht des Servers.
- Der **Browser-Test** misst die HTTP-Rundlaufzeit zwischen dem aktuellen Gerät und LagWatch. Er startet auf Anfrage. Seine Ergebnisse werden getrennt vom Serververlauf und dessen CSV-Export gehalten.

Wenn du ein Ziel pausierst, laufen dafür keine weiteren Messungen. Archivierst du es, bleibt sein Verlauf bis zum Ablauf der eingestellten Speicherdauer verfügbar.

Ziele können ICMP blockieren oder niedriger priorisieren. Wähle Ziele, die zuverlässig auf ICMP antworten. Das Gateway hilft bei der Diagnose deines lokalen Netzes. Ein separates Ziel außerhalb des LAN hilft, die Verbindung dahinter zu untersuchen.

## Fehlerbehebung

| Symptom | Was du prüfen kannst |
| --- | --- |
| Dashboard nicht erreichbar | Führe `docker compose ps` aus und prüfe die Logs. Verwende auf einem anderen Gerät den SSH-Tunnel oder die eigens konfigurierte LAN-Adresse. |
| Port belegt | Trage in `.env` einen freien Port ein und starte den Compose-Dienst neu. Verwende den neuen Port in der Adresse oder im SSH-Tunnel. |
| Gateway fehlt | Prüfe mit `ip route show default` oder `ip -6 route show default`, ob der Host eine Standardroute hat. Du kannst weiterhin ein bekanntes Ziel manuell eintragen. Die Route stammt aus dem Netzwerk-Namespace, in dem LagWatch läuft. |
| Messfehler | Führe `ping -c 1 127.0.0.1` als Dienstbenutzer oder `docker compose exec lagwatch ping -c 1 127.0.0.1` aus. Prüfe iputils, Berechtigungen und DNS. Tritt bei Rootless Docker im Hostnetzwerk ein Berechtigungsfehler auf, nutze die reguläre Docker Engine auf dem Host oder die native Installation. |
| Fortlaufende Zeitüberschreitungen | Prüfe, ob das Ziel ICMP zulässt und vom LagWatch-Host erreichbar ist. Vergleiche es mit einer Messung zum Gateway. |

## Entwicklung

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

Die Release-Prüfungen sind im [Testbericht](docs/verification.md) dokumentiert. Weitere Informationen stehen im [Leitfaden für Beiträge](CONTRIBUTING.md), in der [Sicherheitsrichtlinie](SECURITY.md) und in der [MIT-Lizenz](LICENSE).
