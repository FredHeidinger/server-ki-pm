"""Probemigration in installieren.sh: Bestand darf nicht verloren gehen, der Verlauf darf wachsen."""

import importlib.util
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

SKRIPT = Path(__file__).resolve().parents[2] / "03-Server" / "skripte" / "bestand.py"
_spec = importlib.util.spec_from_file_location("bestand", SKRIPT)
assert _spec is not None and _spec.loader is not None
bestand = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bestand)


def _datenbank(pfad: Path, ereignisse: int) -> Path:
    with sqlite3.connect(pfad) as z:
        for t in bestand.TABELLEN:
            z.execute(f"create table steuerung_{t} (id integer primary key)")
        z.executemany("insert into steuerung_auftrag (id) values (?)", [(1,), (2,)])
        z.executemany(
            "insert into steuerung_ereignis (id) values (?)", [(i,) for i in range(ereignisse)]
        )
    return pfad


def test_zaehlen_in_fester_reihenfolge(tmp_path):
    db = _datenbank(tmp_path / "k.sqlite3", 56)
    zahlen = bestand.zaehlen(db)
    assert zahlen[bestand.TABELLEN.index("auftrag")] == 2
    assert zahlen[bestand.TABELLEN.index("ereignis")] == 56


def _zahlen(**werte):
    return [werte.get(t, 3) for t in bestand.NAMEN]


def test_verlauf_darf_wachsen_sonst_nichts():
    # Fall vom Server-Update mit Migration 0008: zwei Umstellungen im Verlauf.
    vorher = _zahlen(ereignis=56, auftrag=9)
    assert bestand.ohne_verlust(vorher, _zahlen(ereignis=58, auftrag=9))
    assert bestand.ohne_verlust(vorher, vorher)
    assert not bestand.ohne_verlust(vorher, _zahlen(ereignis=55, auftrag=9))
    assert not bestand.ohne_verlust(vorher, _zahlen(ereignis=58, auftrag=8))
    assert not bestand.ohne_verlust(vorher, _zahlen(ereignis=56, auftrag=10))


def test_tabellen_frueherer_stufen_und_texte_zaehlen_mit():
    # A-8: Texte und Daten ohne Code dürfen bei einem Update ebenso wenig verschwinden.
    vorher = _zahlen()
    for tabelle in ("unterlage", "unterlagenversion", "funktion", "nachweis", "externeaktion"):
        assert not bestand.ohne_verlust(vorher, _zahlen(**{tabelle: 2})), tabelle


def test_alle_gezaehlten_tabellen_gibt_es_im_modell():
    from django.apps import apps

    tabellen = {m._meta.db_table for m in apps.get_app_config("steuerung").get_models()}
    assert {f"steuerung_{t}" for t in bestand.TABELLEN} <= tabellen


def test_jede_modelltabelle_wird_gezaehlt_oder_ist_ausdruecklich_fluechtig():
    # Lücke nach KIPM-47: steuerung_wissenskante kam ohne Eintrag hinzu.
    from django.apps import apps

    tabellen = {m._meta.db_table for m in apps.get_app_config("steuerung").get_models()}
    erfasst = {f"steuerung_{t}" for t in (*bestand.TABELLEN, *bestand.FLUECHTIG)}
    assert tabellen - erfasst == set()
    assert "wissenskante" in bestand.TABELLEN


def test_gezaehlte_spalten_gibt_es_im_modell():
    from django.apps import apps

    for tabelle, spalte, _ in bestand.SPALTEN:
        modell = next(
            m
            for m in apps.get_app_config("steuerung").get_models()
            if m._meta.db_table == f"steuerung_{tabelle}"
        )
        assert spalte in {f.column for f in modell._meta.fields}, (tabelle, spalte)


def _bindungen(pfad: Path, regeln: list[str]) -> Path:
    with sqlite3.connect(pfad) as z:
        z.execute(
            "create table steuerung_werkbankprojektbindung"
            " (id integer primary key, schreibregeln text not null, schreibregeln_am datetime)"
        )
        z.executemany(
            "insert into steuerung_werkbankprojektbindung (schreibregeln, schreibregeln_am)"
            " values (?, ?)",
            [(r, None if r == "{}" else "2026-12-03 01:00:00") for r in regeln],
        )
    return pfad


def test_geleerte_schreibregeln_fallen_auf(tmp_path):
    # KIPM-48: eine Migration, die die gemeldeten Schreibregeln zurücksetzt, verliert Bestand,
    # obwohl keine Zeile verschwindet.
    vorher = bestand.zaehlen(_bindungen(tmp_path / "v.sqlite3", ['{"max": 6}', '{"max": 4}', "{}"]))
    nachher = bestand.zaehlen(_bindungen(tmp_path / "n.sqlite3", ['{"max": 6}', "{}", "{}"]))
    assert vorher[bestand.NAMEN.index("werkbankprojektbindung.schreibregeln")] == 2
    assert vorher[bestand.NAMEN.index("werkbankprojektbindung.schreibregeln_am")] == 2
    fehler = bestand.abweichungen(vorher, nachher)
    assert any(f.startswith("werkbankprojektbindung.schreibregeln ") for f in fehler), fehler
    assert bestand.ohne_verlust(vorher, vorher)


def test_fehlende_spalte_zaehlt_null(tmp_path):
    # Datenbank vor Migration 0040: die Tabelle gibt es, die Spalten noch nicht.
    db = _datenbank(tmp_path / "alt.sqlite3", 1)
    zahlen = bestand.zaehlen(db)
    assert zahlen[bestand.NAMEN.index("werkbankprojektbindung.schreibregeln")] == 0


def test_fehlende_tabelle_zaehlt_null(tmp_path):
    db = tmp_path / "alt.sqlite3"
    with sqlite3.connect(db) as z:
        z.execute("create table steuerung_auftrag (id integer primary key)")
        z.execute("insert into steuerung_auftrag (id) values (1)")
    zahlen = bestand.zaehlen(db)
    assert zahlen[bestand.TABELLEN.index("auftrag")] == 1
    assert zahlen[bestand.TABELLEN.index("funktion")] == 0


def test_kommandozeile_wie_in_installieren_sh(tmp_path):
    vorher = tmp_path / "vorher.sqlite3"
    nachher = tmp_path / "nachher.sqlite3"
    _datenbank(vorher, 56)
    _datenbank(nachher, 58)

    def rufe(*args):
        # Wie auf dem Server mit UTF-8; eine Windows-Konsole (cp1252) kann „→“ nicht ausgeben.
        return subprocess.run(
            [sys.executable, str(SKRIPT), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            check=False,
        )

    v = rufe("zaehlen", str(vorher)).stdout.strip()
    n = rufe("zaehlen", str(nachher)).stdout.strip()
    assert rufe("vergleichen", v, n).returncode == 0
    weniger = rufe("vergleichen", n, v)
    assert weniger.returncode == 4 and "ereignis" in weniger.stdout
    skript = (SKRIPT.parent / "installieren.sh").read_text(encoding="utf-8")
    assert '"$SKRIPTE/bestand.py" vergleichen' in skript
