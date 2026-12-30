"""KIPM-70: Serverskript ``testergebnisse.py`` – liest beim Testserver, mehr nicht.

Die SSH-Verbindung und der Aufruf der Anwendung sind durch kleine Programme ersetzt, die festhalten,
womit sie gerufen wurden.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SKRIPTE = Path(__file__).resolve().parents[2] / "03-Server" / "skripte"
_spec = importlib.util.spec_from_file_location("testergebnisse", SKRIPTE / "testergebnisse.py")
assert _spec is not None and _spec.loader is not None
skript = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(skript)

ADRESSE = ".".join(["192", "168", "254", "9"])
RECHNER = "ssh-ed25519 " + "A" * 68


class Ort:
    def __init__(self, ordner: Path):
        self.ordner = ordner
        self.konfig = ordner / "konfig"
        self.antworten()

    def antworten(self, **werte) -> None:
        """Je Rolle Rückgabewert, Ausgabe und Fehlerausgabe."""
        alle = {
            "ssh": [0, '{"fassung": 1, "laeufe": {}}', ""],
            "projekte": [0, "synth-a synth-b\n", ""],
            "eintragen": [0, '{"eingetragen": 0, "uebergangen": {}}\n', ""],
        }
        datei = self.ordner / "antwort.json"
        datei.write_text(json.dumps(alle | werte), encoding="utf-8")

    def rufe(self) -> list:
        datei = self.ordner / "rufe.jsonl"
        zeilen = datei.read_text(encoding="utf-8").splitlines() if datei.exists() else []
        return [json.loads(z) for z in zeilen]

    def stand(self) -> dict:
        return json.loads((self.ordner / "stand.json").read_text(encoding="utf-8"))


@pytest.fixture
def ort(tmp_path, monkeypatch):
    """Ein Testserver, der antwortet, und eine Anwendung mit zwei Projekten."""
    falsch = tmp_path / "falsch.py"
    falsch.write_text(
        "import json, os, sys, time\n"
        "ordner, rolle, argumente = sys.argv[1], sys.argv[2], sys.argv[3:]\n"
        "eingabe = sys.stdin.read() if argumente[:1] == ['eintragen'] else ''\n"
        "umgebung = os.environ.get('KIPM_DATEN_DIR')\n"
        "with open(os.path.join(ordner, 'rufe.jsonl'), 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps([rolle, argumente, eingabe, umgebung]) + '\\n')\n"
        "with open(os.path.join(ordner, 'antwort.json'), encoding='utf-8') as f:\n"
        "    rc, text, fehler = json.load(f)[rolle if rolle != 'app' else argumente[0]]\n"
        "sys.stdout.write(text); sys.stderr.write(fehler); sys.exit(rc)\n",
        encoding="utf-8",
    )

    konfig = tmp_path / "konfig"
    konfig.mkdir()
    (konfig / "adresse.txt").write_text(ADRESSE + "\n", encoding="ascii")
    (konfig / "zugang").write_text("privat\n", encoding="ascii")
    (konfig / "bekannte_rechner").write_text(f"testserver {RECHNER}\n", encoding="ascii")
    umgebung = tmp_path / "kipm.env"
    umgebung.write_text("# Kommentar\nKIPM_DATEN_DIR=/var/lib/kipm\n", encoding="utf-8")
    monkeypatch.setattr(skript, "KONFIG", konfig)
    monkeypatch.setattr(skript, "STAND", tmp_path / "stand.json")
    monkeypatch.setattr(skript, "UMGEBUNG", umgebung)
    monkeypatch.setattr(skript, "SSH", [sys.executable, str(falsch), str(tmp_path), "ssh"])
    monkeypatch.setattr(skript, "APP", [sys.executable, str(falsch), str(tmp_path), "app"])
    return Ort(tmp_path)


def test_liest_und_reicht_weiter(ort):
    ort.antworten(ssh=[0, '{"fassung": 1, "laeufe": {"synth-a": []}}', ""])
    assert skript.main([]) == 0
    (_, projekte, _, umgebung), (rolle, ssh, _, _), (_, eintragen, eingabe, _) = ort.rufe()
    assert projekte == ["projekte"] and umgebung == "/var/lib/kipm"
    assert rolle == "ssh" and ssh[-1] == "laeufe synth-a synth-b"
    assert ssh[-2] == f"testleser@{ADRESSE}"
    for option in ("BatchMode=yes", "StrictHostKeyChecking=yes", "HostKeyAlias=testserver"):
        assert option in ssh
    assert eintragen[:2] == ["eintragen", "--gelesen"] and eintragen[2].isdigit()
    assert json.loads(eingabe)["laeufe"] == {"synth-a": []}
    assert ort.stand()["letzter_abruf"] and not ort.stand().get("fehler")


def test_programme_stehen_mit_vollem_pfad_da():
    """cron sucht nur in /usr/bin und /bin. runuser liegt in /usr/sbin und startet die Anwendung als
    Kindprozess, der nach der Zeitgrenze weiterliefe; setpriv wird selbst zur Anwendung."""
    zeile = (SKRIPTE / "testergebnisse.py").read_text(encoding="utf-8")
    for programm in ("/usr/bin/setpriv", "/usr/bin/ssh", "/usr/bin/ssh-keygen"):
        assert f'"{programm}"' in zeile
    assert "runuser" not in zeile


@pytest.mark.parametrize("danach", [{}, {"projekte": [0, "\n", ""]}])
def test_uebergangene_laeufe_stehen_im_stand_bis_es_keine_mehr_gibt(ort, danach):
    uebergangen = {"synth-a": ["synth-a-20261229-010203: Angaben nicht lesbar"]}
    antwort = json.dumps({"eingetragen": 0, "uebergangen": uebergangen})
    ort.antworten(eintragen=[0, antwort, ""])
    assert skript.main([]) == 0
    abruf = ort.stand()["letzter_abruf"]
    assert ort.stand()["uebergangen"] == uebergangen
    ort.antworten(**danach)
    assert skript.main([]) == 0
    assert ort.stand()["uebergangen"] == {}
    assert ort.stand()["letzter_abruf"] >= abruf


def test_unerwartete_antwort_der_anwendung_steht_im_stand(ort):
    ort.antworten(eintragen=[0, "alles gut", ""])
    assert skript.main([]) == 1
    assert "KI-PM" in ort.stand()["fehler"]


def test_einrichten_prueft_auch_die_eigene_anwendung(ort, capsys):
    (ort.konfig / "zugang.pub").write_text("ssh-ed25519 AAAAneu kipm")
    ort.antworten(projekte=[1, "", "no such table"])
    assert skript.main(["--einrichten", ADRESSE, RECHNER]) == 1
    ausgabe = capsys.readouterr().out
    assert "no such table" in ausgabe and "AAAAneu" in ausgabe


def test_ohne_server_tests_wird_der_testserver_nicht_angerufen(ort):
    ort.antworten(projekte=[0, "\n", ""])
    assert skript.main([]) == 0
    assert [r[0] for r in ort.rufe()] == ["app"]


def test_nicht_eingerichtet_tut_nichts(ort):
    (ort.konfig / "zugang").unlink()
    assert skript.main([]) == 0
    assert ort.rufe() == [] and not (ort.ordner / "stand.json").exists()


def test_nicht_erreichbar_aendert_nichts_und_steht_im_stand(ort):
    assert skript.main([]) == 0
    letzter = ort.stand()["letzter_abruf"]
    ort.antworten(ssh=[255, "", "ssh: connect to host: Connection timed out"])
    assert skript.main([]) == 1
    assert ort.rufe()[-1][0] == "ssh"  # nichts weitergereicht
    assert ort.stand()["letzter_abruf"] == letzter
    assert "timed out" in ort.stand()["fehler"]


def test_unerwarteter_projektname_geht_nicht_hinaus(ort):
    ort.antworten(projekte=[0, "synth-a ;reboot\n", ""])
    assert skript.main([]) == 1
    assert [r[0] for r in ort.rufe()] == ["app"]
    assert "Projekt" in ort.stand()["fehler"]


def test_zu_grosse_antwort_wird_verworfen(ort, monkeypatch):
    monkeypatch.setattr(skript, "GRENZE", 10)
    assert skript.main([]) == 1
    assert [r[0] for r in ort.rufe()] == ["app", "ssh"]
    assert "groß" in ort.stand()["fehler"]


def test_abgelehnte_antwort_steht_im_stand(ort):
    ort.antworten(eintragen=[1, "", "CommandError: Die Antwort ist nicht lesbar."])
    assert skript.main([]) == 1
    assert "nicht lesbar" in ort.stand()["fehler"]


def test_einrichten_legt_schluessel_an_und_zeigt_nur_den_oeffentlichen(ort, monkeypatch, capsys):
    for datei in ort.konfig.iterdir():
        datei.unlink()
    keygen = ort.ordner / "keygen.py"
    keygen.write_text(
        "import sys\nziel = sys.argv[-1]\n"
        "open(ziel, 'w').write('GEHEIM')\n"
        "open(ziel + '.pub', 'w').write('ssh-ed25519 AAAAneu kipm')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(skript, "SSH_KEYGEN", [sys.executable, str(keygen)])
    assert skript.main(["--einrichten", ADRESSE, RECHNER]) == 0
    ausgabe = capsys.readouterr().out
    assert "ssh-ed25519 AAAAneu kipm" in ausgabe and "GEHEIM" not in ausgabe
    assert (ort.konfig / "adresse.txt").read_text().strip() == ADRESSE
    assert (ort.konfig / "bekannte_rechner").read_text() == f"testserver {RECHNER}\n"
    assert "Der Zugang funktioniert" in ausgabe
    # Noch einmal: derselbe Schlüssel bleibt, sonst müsste der Testserver neu eingerichtet werden.
    (ort.konfig / "zugang.pub").write_text("ssh-ed25519 AAAAalt kipm")
    assert skript.main(["--einrichten", ADRESSE, RECHNER]) == 0
    assert "AAAAalt" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("fehler", "satz"),
    [
        ("testleser@x: Permission denied (publickey).", "erreichbar"),
        ("ssh: connect to host: Connection timed out", "nicht erreichbar"),
        ("Host key verification failed.", "nicht erreichbar"),
    ],
)
def test_einrichten_sagt_ob_der_testserver_erreichbar_ist(ort, capsys, fehler, satz):
    (ort.konfig / "zugang.pub").write_text("ssh-ed25519 AAAAneu kipm")
    ort.antworten(ssh=[255, "", fehler])
    assert skript.main(["--einrichten", ADRESSE, RECHNER]) == 0
    assert f"Testserver {satz}" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("adresse", "rechner"), [("kein-rechner", RECHNER), (ADRESSE, "ssh-rsa AAAA"), (ADRESSE, "x")]
)
def test_einrichten_weist_unpassende_angaben_ab(ort, adresse, rechner):
    assert skript.main(["--einrichten", adresse, rechner]) == 2
    assert (ort.konfig / "bekannte_rechner").read_text() == f"testserver {RECHNER}\n"


def test_installation_richtet_skript_und_zeitplan_ein():
    installieren = (SKRIPTE / "installieren.sh").read_text(encoding="utf-8")
    assert '"$SKRIPTE/testergebnisse.py" /usr/local/sbin/kipm-testergebnisse' in installieren
    zeitplan = next(z for z in installieren.splitlines() if "/etc/cron.d/kipm-testergebnisse" in z)
    # Ein hängender Abruf verhindert den nächsten; geschrieben wird kein wachsendes Protokoll.
    assert "root flock -n " in zeitplan and "/usr/local/sbin/kipm-testergebnisse" in zeitplan
    assert ">/dev/null 2>&1" in zeitplan
    assert "/var/lib/kipm-testdienst" in installieren
    assert "openssh-client" in installieren
