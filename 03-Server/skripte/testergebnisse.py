#!/usr/bin/python3
"""Ergebnisse der Testläufe vom Testserver abholen (KIPM-70). Läuft im Container als root, alle zwei Minuten.

  kipm-testergebnisse                                    fragt beim Testserver nach und trägt die Antwort ein
  kipm-testergebnisse --einrichten ADRESSE RECHNERSCHLÜSSEL
                                                         legt den Zugang an und zeigt seinen öffentlichen Schlüssel

Der Schlüssel darf beim Testserver nur lesen: sshd führt dort für ihn immer dasselbe Leseprogramm aus. Umgekehrt gibt es
keinen Weg. Die Antwort sind fremde Daten; geprüft und eingetragen wird sie von manage.py testdienst unter dem Dienstkonto.
Ohne Einrichtung tut das Skript nichts. Gefragt wird für jedes aktive Projekt. Wie es zuletzt ausging, steht in
stand.json; daraus warnt die Testliste (steuerung/testdienst.py). Nur Standardbibliothek und ssh.
"""

import argparse
import ipaddress
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

KONFIG = Path("/etc/kipm/testdienst")
UMGEBUNG = Path("/etc/kipm/kipm.env")
# Eigener Ordner von root: im Datenordner könnte das Dienstkonto Verknüpfungen auslegen
STAND = Path("/var/lib/kipm-testdienst/stand.json")
# Volle Pfade: cron sucht nur in /usr/bin und /bin. setpriv wird selbst zur Anwendung, statt sie als Kindprozess zu starten;
# nach der Zeitgrenze läuft so nichts weiter.
APP = [
    "/usr/bin/setpriv", "--reuid=kipm", "--regid=kipm", "--init-groups", "--",
    "/opt/kipm/venv/bin/python", "/opt/kipm/app/manage.py", "testdienst",
]  # fmt: skip
SSH = ["/usr/bin/ssh"]
SSH_KEYGEN = ["/usr/bin/ssh-keygen"]
ZEIT = 60
GRENZE = 20_000_000  # mehr, als der Testserver für hundert Läufe mit langen Hinweisen und Auszügen schreibt
PROJEKT = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
RECHNER = re.compile(r"ssh-ed25519 [A-Za-z0-9+/=]{68}")


class Fehler(Exception):
    """Erwartbarer Fehler; steht danach im Stand."""


def _umgebung() -> dict[str, str]:
    """Die Einstellungen der Anwendung aus kipm.env (NAME=Wert je Zeile) über der eigenen Umgebung."""
    werte = {}
    for zeile in UMGEBUNG.read_text(encoding="utf-8").splitlines():
        name, gleich, wert = zeile.strip().partition("=")
        if gleich and re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
            werte[name] = wert.strip().strip("\"'")
    return {**os.environ, **werte, "PYTHONUTF8": "1"}


def _app(*argumente: str, eingabe: str = "") -> str:
    try:
        lauf = subprocess.run(
            [*APP, *argumente], input=eingabe.encode(), capture_output=True, timeout=ZEIT, check=False, env=_umgebung(), cwd="/"
        )
    except (OSError, subprocess.TimeoutExpired) as f:
        raise Fehler(f"KI-PM antwortet nicht: {type(f).__name__}") from f
    if lauf.returncode:
        raise Fehler("KI-PM: " + (lauf.stderr.decode("utf-8", errors="replace").strip()[-300:] or "ohne Meldung"))
    return lauf.stdout.decode("utf-8", errors="replace")


def _ssh(wunsch: str) -> str:
    """Eine Frage an den Testserver, begrenzt in Zeit und Größe: Seine Antwort darf hier nichts füllen."""
    adresse = (KONFIG / "adresse.txt").read_text(encoding="ascii").strip()
    optionen = {
        "BatchMode": "yes", "IdentitiesOnly": "yes", "StrictHostKeyChecking": "yes", "HostKeyAlias": "testserver",
        "UserKnownHostsFile": str(KONFIG / "bekannte_rechner"), "GlobalKnownHostsFile": "/dev/null", "ConnectTimeout": "10",
        "ServerAliveInterval": "10", "ServerAliveCountMax": "2",
    }  # fmt: skip
    befehl = [*SSH, "-F", "none", "-T", "-i", str(KONFIG / "zugang")]
    for name, wert in optionen.items():
        befehl += ["-o", f"{name}={wert}"]
    try:
        prozess = subprocess.Popen(
            [*befehl, f"testleser@{adresse}", wunsch], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
    except OSError as f:
        raise Fehler(f"ssh startet nicht: {type(f).__name__}") from f
    meldung = []
    leser = threading.Thread(target=lambda: meldung.append(prozess.stderr.read(4000)), daemon=True)
    uhr = threading.Timer(ZEIT, prozess.kill)
    with prozess:
        leser.start()
        uhr.start()
        try:
            daten = prozess.stdout.read(GRENZE + 1)
            if len(daten) > GRENZE:
                prozess.kill()
                raise Fehler("Die Antwort des Testservers ist zu groß")
            prozess.wait()
        finally:
            uhr.cancel()
            leser.join(5)
    if prozess.returncode:
        text = b"".join(meldung).decode("utf-8", errors="replace").strip()
        raise Fehler("Testserver: " + (text[-300:] or f"Verbindung ohne Antwort beendet ({prozess.returncode})"))
    return daten.decode("utf-8", errors="replace")


def stand_schreiben(**aenderung) -> None:
    """Wie es zuletzt ausging. Lesbar für den Dienst; enthält kein Geheimnis."""
    try:
        stand = json.loads(STAND.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        stand = {}
    tmp = STAND.with_name(f"{STAND.name}.tmp")
    tmp.write_text(json.dumps(stand | aenderung, ensure_ascii=False), encoding="utf-8")
    tmp.chmod(0o644)
    os.replace(tmp, STAND)


def abholen() -> int:
    if not all((KONFIG / name).is_file() for name in ("adresse.txt", "zugang", "bekannte_rechner")):
        return 0
    try:
        projekte = _app("projekte").split()
        if not projekte:
            stand_schreiben(fehler="", uebergangen={})
            return 0
        if not all(PROJEKT.fullmatch(p) for p in projekte):
            raise Fehler("Ein Projektname passt nicht zum Testdienst; es wurde nicht gefragt")
        gelesen = int(time.time())
        antwort = _ssh("laeufe " + " ".join(projekte))
        meldung = _app("eintragen", "--gelesen", str(gelesen), eingabe=antwort).strip()
        try:
            uebergangen = json.loads(meldung)["uebergangen"]
        except (ValueError, KeyError, TypeError) as f:
            raise Fehler("KI-PM: unerwartete Antwort beim Eintragen") from f
    except Fehler as f:
        stand_schreiben(fehler=str(f))
        print(f, file=sys.stderr)
        return 1
    stand_schreiben(letzter_abruf=datetime.now(UTC).isoformat(timespec="seconds"), fehler="", uebergangen=uebergangen)
    print(meldung)
    return 0


def einrichten(adresse: str, rechner: str) -> int:
    """Legt den Zugang an. Ein vorhandener Schlüssel bleibt, sonst müsste der Testserver neu eingerichtet werden."""
    try:
        passt = ipaddress.ip_address(adresse).is_private and RECHNER.fullmatch(rechner)
    except ValueError:
        passt = False
    if not passt:
        print("Erwartet: Heimnetzadresse des Testservers und sein Rechnerschlüssel (ssh-ed25519 …).", file=sys.stderr)
        return 2
    KONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (KONFIG / "zugang.pub").is_file():
        subprocess.run([*SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "kipm", "-f", str(KONFIG / "zugang")], check=True)
    (KONFIG / "adresse.txt").write_text(adresse + "\n", encoding="ascii", newline="\n")
    (KONFIG / "bekannte_rechner").write_text(f"testserver {rechner}\n", encoding="ascii", newline="\n")
    print("Öffentlicher Schlüssel von KI-PM (kein Geheimnis):\n" + (KONFIG / "zugang.pub").read_text(encoding="ascii").strip())
    try:
        _app("projekte")
    except Fehler as f:
        print(f"Die Anwendung lässt sich so nicht aufrufen, Ergebnisse kämen nicht an: {f}")
        return 1
    try:
        _ssh("laeufe probe")
        print("Der Zugang funktioniert.")
    except Fehler as f:
        if "Permission denied" in str(f):
            print("Testserver erreichbar; dort fehlt noch dieser Schlüssel.")
        else:
            print(f"Testserver nicht erreichbar: {f}")
    return 0


def main(argumente: list[str] | None = None) -> int:
    teile = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    teile.add_argument("--einrichten", nargs=2, metavar=("ADRESSE", "RECHNERSCHLÜSSEL"))
    a = teile.parse_args(argumente)
    return einrichten(*a.einrichten) if a.einrichten else abholen()


if __name__ == "__main__":
    sys.exit(main())
