"""KIPM-70: KI-PM holt Ergebnisse beim Testserver ab (``steuerung/testdienst.py``).

Das Serverskript ``testergebnisse.py`` liest beim Testserver und reicht die Antwort an
``manage.py testdienst eintragen`` weiter. Die Antwort sind fremde Daten: Was nicht passt, wird
übergangen und gezählt, nie geraten.
"""

import importlib.util
import io
import json
import time
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from steuerung import dienst, testdienst, tests_liste
from steuerung.models import Ereignis, Test, Testlauf
from tests.test_mcp import _werkzeug

pytestmark = pytest.mark.django_db

STAND = "f0c69eb" + "0" * 33


def _test(akteur, projekt, **mehr) -> Test:
    mehr.setdefault("ort", "server")
    return tests_liste.anlegen(akteur, projekt, name="Alles", ausfuehrung="uv run pytest", **mehr)


def _zeit(zeit) -> str:
    return f"{zeit.astimezone(tz=None):%Y-%m-%dT%H:%M:%S%z}"


def _lauf(kennung, **mehr) -> dict:
    jetzt = timezone.now()
    return {
        "kennung": kennung,
        "test": "T-1",
        "ausgang": "bestanden",
        "rueckgabe": 0,
        "stand": STAND,
        "befehl": ["python", "tests/alles.py"],
        "beginn": _zeit(jetzt),
        "ende": _zeit(jetzt + timedelta(minutes=2)),
        "grund": None,
        "uebersprungen": [],
        "protokoll": "ERGEBNIS: GRÜN\n",
    } | mehr


def _antwort(**laeufe) -> str:
    return json.dumps({"fassung": 1, "laeufe": {k.replace("_", "-"): v for k, v in laeufe.items()}})


def _eintragen(text, **mehr) -> dict:
    return testdienst.eintragen(text, **mehr)


def test_nur_projekte_mit_server_tests_werden_abgefragt(akteur, projekt, projekt_b):
    assert testdienst.projekte() == []
    _test(akteur, projekt, ort="pc", ort_grund="Windows")
    _test(akteur, projekt_b, ort="beides")
    assert testdienst.projekte() == ["synth-b"]
    t = _test(akteur, projekt)
    assert testdienst.projekte() == ["synth-a", "synth-b"]
    tests_liste.nicht_mehr_gebraucht(akteur, t, erwartete_revision=1, grund="weg")
    assert testdienst.projekte() == ["synth-b"]


def test_ein_offener_lauf_wird_auch_nach_einem_ortswechsel_abgeholt(akteur, projekt):
    t = _test(akteur, projekt)
    kennung = "synth-a-20261229-010203"
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.aendern(akteur, t, erwartete_revision=1, ort="pc", ort_grund="Windows")
    assert testdienst.projekte() == ["synth-a"]
    assert _eintragen(_antwort(synth_a=[_lauf(kennung)]))["eingetragen"] == 1
    assert testdienst.projekte() == []


def test_ein_verschwundener_lauf_haelt_die_abfrage_nicht_ewig_offen(akteur, projekt, settings):
    t = _test(akteur, projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung="synth-a-20261229-010203")
    tests_liste.aendern(akteur, t, erwartete_revision=1, ort="pc", ort_grund="Windows")
    _eintragen(_antwort(synth_a=[]), gelesen_am=timezone.now() + timedelta(seconds=1))
    assert testdienst.projekte() == []
    assert testdienst.warnung(projekt) == ""


def test_ergebnis_wird_eingetragen(akteur, projekt):
    t = _test(akteur, projekt)
    kennung = "synth-a-20261229-010203"
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    ergebnis = _eintragen(_antwort(synth_a=[_lauf(kennung, uebersprungen=["test_x: Windows"])]))
    assert ergebnis == {"eingetragen": 1, "uebergangen": {}}
    lauf = Testlauf.objects.get()
    assert lauf.ausgang == "bestanden" and lauf.befehl == "python tests/alles.py"
    assert lauf.uebersprungen == ["test_x: Windows"] and lauf.stand == STAND
    # Zweites Abholen: nichts mehr zu tun.
    vorher = Ereignis.objects.count()
    assert _eintragen(_antwort(synth_a=[_lauf(kennung)]))["eingetragen"] == 0
    assert Ereignis.objects.count() == vorher


def test_mehrere_laeufe_werden_in_der_reihenfolge_ihres_beginns_eingetragen(akteur, projekt):
    t = _test(akteur, projekt)
    jetzt = timezone.now()
    Test.objects.filter(pk=t.pk).update(geaendert_am=jetzt - timedelta(hours=3))
    frueh = _lauf("synth-a-20261229-010000", beginn=_zeit(jetzt - timedelta(hours=2)), rueckgabe=1)
    frueh["ausgang"] = "fehlgeschlagen"
    spaet = _lauf("synth-a-20261229-030000", beginn=_zeit(jetzt - timedelta(hours=1)))
    assert _eintragen(_antwort(synth_a=[spaet, frueh]))["eingetragen"] == 2
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN
    kennungen = list(Testlauf.objects.order_by("pk").values_list("laufkennung", flat=True))
    assert kennungen == ["synth-a-20261229-010000", "synth-a-20261229-030000"]


@pytest.mark.parametrize(
    "falsch",
    [
        {"kennung": "synth-b-20261229-010203"},
        {"kennung": 7},
        {"test": None},
        {"beginn": "gestern"},
        {"beginn": None},
        {"rueckgabe": "0"},
        {"ausgang": None},
        {"uebersprungen": "viele"},
        {"befehl": ["x" * 5000]},
        {"befehl": ["x", *[""] * 5000]},
        {"rueckgabe": 2**70},
        {"beginn": "0001-01-01T00:00:00+14:00"},
        {"protokoll": "halbes Zeichen \ud800"},
    ],
)
def test_unpassendes_wird_uebergangen_und_gezaehlt(akteur, projekt, falsch):
    _test(akteur, projekt)
    kaputt = _lauf("synth-a-20261229-010203") | falsch
    ergebnis = _eintragen(_antwort(synth_a=[kaputt, "kein Eintrag"]))
    assert ergebnis["eingetragen"] == 0 and len(ergebnis["uebergangen"]["synth-a"]) == 2
    assert all("nicht lesbar" in text for text in ergebnis["uebergangen"]["synth-a"])
    assert not Testlauf.objects.exists()


def test_ein_unpassender_eintrag_haelt_die_anderen_nicht_auf(akteur, projekt):
    _test(akteur, projekt)
    kaputt = _lauf("synth-a-20261229-010000", rueckgabe=2**70)
    gut = _lauf("synth-a-20261229-020000")
    assert _eintragen(_antwort(synth_a=[kaputt, gut])) == {
        "eingetragen": 1,
        "uebergangen": {"synth-a": ["synth-a-20261229-010000: Angaben nicht lesbar"]},
    }


def test_ein_fehler_bei_einem_projekt_haelt_die_anderen_nicht_auf(
    akteur, projekt, projekt_b, monkeypatch
):
    _test(akteur, projekt), _test(akteur, projekt_b)
    echt = tests_liste.serverlauf_melden

    def melden(ziel, meldung):
        if ziel.kennung == "synth-a":
            raise IntegrityError("UNIQUE constraint failed")
        return echt(ziel, meldung)

    monkeypatch.setattr(tests_liste, "serverlauf_melden", melden)
    ergebnis = _eintragen(
        _antwort(
            synth_a=[_lauf("synth-a-20261229-010203")], synth_b=[_lauf("synth-b-20261229-010203")]
        )
    )
    assert ergebnis["eingetragen"] == 1 and list(ergebnis["uebergangen"]) == ["synth-a"]
    assert "UNIQUE" not in str(ergebnis)


def test_nicht_eintragbarer_lauf_wird_mit_grund_genannt_bis_er_passt(akteur, projekt):
    """Auch nach einem langen Ausfall: Sonst erführe niemand von einem Lauf vom Freitag."""
    _test(akteur, projekt)
    alt = _zeit(timezone.now() - timedelta(days=9))
    antwort = _antwort(synth_a=[_lauf("synth-a-20261220-010203", test="T-2", beginn=alt)])
    text = "synth-a-20261220-010203: Den Test T-2 gibt es in synth-a nicht."
    assert _eintragen(antwort)["uebergangen"] == {"synth-a": [text]}
    _test(akteur, projekt)
    assert _eintragen(antwort) == {"eingetragen": 1, "uebergangen": {}}


def test_vertauschte_laufkennungen_kosten_keinen_zweiten_lauf(akteur, projekt):
    eins, zwei = _test(akteur, projekt), _test(akteur, projekt)
    a, x = "synth-a-20261229-010203", "synth-a-20261229-010204"
    tests_liste.lauf_beginnen(akteur, zwei, laufkennung=a)
    tests_liste.lauf_beginnen(akteur, eins, laufkennung=x)
    ergebnis = _eintragen(_antwort(synth_a=[_lauf(a, test="T-1"), _lauf(x, test="T-2")]))
    assert ergebnis == {"eingetragen": 2, "uebergangen": {}}
    eins.refresh_from_db(), zwei.refresh_from_db()
    assert (eins.zustand, zwei.zustand) == (Test.BESTANDEN, Test.BESTANDEN)


def test_fremder_text_kostet_keine_zeit(akteur, projekt):
    """Viele Anfänge eines Schlüssels ohne Ende: Die Suche danach wächst sonst quadratisch, und
    währenddessen kann niemand in KI-PM schreiben."""
    t = _test(akteur, projekt)
    kennung = "synth-a-20261229-010203"
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    boese = ("-----BEGIN PRIVATE" + " KEY-----") * 60_000
    beginn = time.monotonic()
    _eintragen(
        _antwort(
            synth_a=[
                _lauf(
                    kennung,
                    protokoll=boese,
                    grund=boese,
                    stand=boese,
                    uebersprungen=[boese, *["x"] * 5000],
                )
            ]
        )
    )
    assert time.monotonic() - beginn < 5
    lauf = Testlauf.objects.get()
    assert lauf.ausgang == Testlauf.BESTANDEN and len(lauf.uebersprungen) == 51


def test_leerraum_in_fremdem_text_kostet_keine_zeit(akteur, projekt):
    """Viel Leerraum hinter dem Anfang eines Schlüssels, in der Ausgabe und in jedem Grund."""
    t = _test(akteur, projekt)
    kennung = "synth-a-20261229-010203"
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    kopf = "-----BEGIN PRIVATE" + " KEY-----\n"
    grund = kopf + " " * 560 + "!"
    beginn = time.monotonic()
    _eintragen(
        _antwort(
            synth_a=[
                _lauf(kennung, protokoll=kopf + " " * 7900 + "!", uebersprungen=[grund] * 1000)
            ]
        )
    )
    assert time.monotonic() - beginn < 2
    assert Testlauf.objects.get().ausgang == Testlauf.BESTANDEN


def test_unspeicherbare_projektnamen_halten_die_anderen_nicht_auf(akteur, projekt):
    t = _test(akteur, projekt)
    kennung = "synth-a-20261229-010203"
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    antwort = json.loads(_antwort(synth_a=[_lauf(kennung)]))
    antwort["laeufe"] |= {"\ud800": [], **{f"p{i}": [] for i in range(40_000)}}
    assert _eintragen(json.dumps(antwort))["eingetragen"] == 1


def test_ein_beim_testserver_unlesbarer_lauf_wird_genannt(akteur, projekt):
    """Von ihm nennt der Testserver nur die Kennung."""
    _test(akteur, projekt)
    kennung = "synth-a-20261229-010203"
    ergebnis = _eintragen(_antwort(synth_a=[{"kennung": kennung}]))
    assert ergebnis["uebergangen"] == {"synth-a": [f"{kennung}: Angaben nicht lesbar"]}


def test_ein_beginn_in_der_zukunft_gilt_ab_jetzt(akteur, projekt):
    """Geht die Uhr des Testservers vor, blieben spätere Läufe sonst als älter liegen."""
    _test(akteur, projekt)
    morgen = _zeit(timezone.now() + timedelta(days=1))
    _eintragen(_antwort(synth_a=[_lauf("synth-a-20261230-010203", beginn=morgen, ende=morgen)]))
    lauf = Testlauf.objects.get()
    assert lauf.begonnen_am <= timezone.now() and lauf.beendet_am <= timezone.now()


@pytest.mark.parametrize(
    ("zahl", "liste", "soll"),
    [(12, 1, 12), (0, 1, 1), (0, 0, 0)]
    + [(w, n, None) for w in (None, -3, 10**6, True, "viele") for n in (0, 1)],
)
def test_zahl_der_uebersprungenen(akteur, projekt, zahl, liste, soll):
    """Eine unbrauchbare Zahl heißt unbekannt, nie null."""
    _test(akteur, projekt)
    eintrag = _lauf(
        "synth-a-20261229-010203", uebersprungen=["a: Windows"] * liste, uebersprungen_zahl=zahl
    )
    _eintragen(_antwort(synth_a=[eintrag]))
    assert Testlauf.objects.get().uebersprungen_zahl == soll


def test_unbekannte_zahl_der_uebersprungenen_bleibt_unbekannt(akteur, projekt):
    _test(akteur, projekt)
    _eintragen(_antwort(synth_a=[_lauf("synth-a-20261229-010203")]))
    assert Testlauf.objects.get().uebersprungen_zahl is None


def test_unlesbares_ergebnis_laesst_den_lauf_nicht_ewig_laufen(akteur, projekt):
    """Der Testdienst nennt den Lauf, aber nicht lesbar: Es kommt kein Ergebnis, der Test wird
    fällig. Kommt es doch noch lesbar, zählt es."""
    t = _test(akteur, projekt)
    kennung = "synth-a-20261229-010203"
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    spaeter = timezone.now() + timedelta(seconds=1)
    _eintragen(_antwort(synth_a=[_lauf(kennung, rueckgabe="0")]), gelesen_am=spaeter)
    t.refresh_from_db()
    assert tests_liste.zustand_jetzt(t) == Test.FAELLIG
    assert _eintragen(_antwort(synth_a=[_lauf(kennung)]))["eingetragen"] == 1
    t.refresh_from_db()
    assert tests_liste.zustand_jetzt(t) == Test.BESTANDEN


def test_eine_ueberlange_liste_wird_nicht_uebernommen(akteur, projekt):
    """Der Testdienst hebt 20 Läufe auf; Hunderte kommen nur von einem gestörten Testserver."""
    _test(akteur, projekt)
    viele = [_lauf(f"synth-a-20261229-{i:06}") for i in range(testdienst.LAEUFE_HOECHSTENS + 1)]
    assert _eintragen(_antwort(synth_a=viele)) == {
        "eingetragen": 0,
        "uebergangen": {"synth-a": [f"{len(viele)} Läufe auf einmal, mehr als erlaubt"]},
    }
    assert not Testlauf.objects.exists()


@pytest.mark.parametrize(
    "text",
    ["", "kein JSON", "[]", '{"fassung": 2, "laeufe": {}}', '{"fassung": 1}', "[" * 200_000],
)
def test_unlesbare_antwort_aendert_nichts(akteur, projekt, text):
    t = _test(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t, laufkennung="synth-a-20261229-010203")
    with pytest.raises(dienst.DienstFehler):
        _eintragen(text)
    lauf.refresh_from_db()
    assert lauf.dienst_fehlt_seit is None


def test_laeufe_eines_projekts_landen_nie_in_einem_anderen(akteur, projekt, projekt_b):
    _test(akteur, projekt), _test(akteur, projekt_b)
    _eintragen(_antwort(synth_b=[_lauf("synth-b-20261229-010203")], unbekannt=[]))
    assert [lauf.test.projekt.kennung for lauf in Testlauf.objects.all()] == ["synth-b"]


def test_unbekannter_lauf_gilt_erst_als_verschwunden_wenn_der_dienst_antwortet(akteur, projekt):
    t = _test(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t, laufkennung="synth-a-20261229-010203")
    # Das Projekt fehlt in der Antwort: darüber sagt sie nichts.
    _eintragen(_antwort())
    # Der Abruf begann vor dem Lauf: Er kann ihn noch nicht kennen.
    _eintragen(_antwort(synth_a=[]), gelesen_am=lauf.begonnen_am - timedelta(seconds=1))
    t.refresh_from_db()
    assert tests_liste.zustand_jetzt(t) == Test.LAEUFT
    lauf.refresh_from_db()
    assert lauf.dienst_fehlt_seit is None
    _eintragen(_antwort(synth_a=[]))
    lauf.refresh_from_db()
    assert lauf.dienst_fehlt_seit is not None


def test_befehl_fuer_das_serverskript(akteur, projekt, projekt_b, monkeypatch, capsys):
    _test(akteur, projekt), _test(akteur, projekt_b)
    call_command("testdienst", "projekte")
    assert capsys.readouterr().out.split() == ["synth-a", "synth-b"]
    monkeypatch.setattr(
        "sys.stdin", io.StringIO(_antwort(synth_a=[_lauf("synth-a-20261229-010203")]))
    )
    call_command("testdienst", "eintragen", "--gelesen", str(int(timezone.now().timestamp())))
    assert json.loads(capsys.readouterr().out) == {"eingetragen": 1, "uebergangen": {}}
    assert Testlauf.objects.get().ausgang == "bestanden"


# --- Der Testserver antwortet nicht ---------------------------------------------------------------


@pytest.fixture
def stand(settings, tmp_path):
    settings.KIPM_TESTDIENST_STAND = tmp_path / "stand.json"

    def schreiben(**inhalt):
        settings.KIPM_TESTDIENST_STAND.write_text(json.dumps(inhalt), encoding="utf-8")

    return schreiben


def test_warnung_nur_bei_offenem_lauf_und_altem_stand(akteur, projekt, stand):
    t = _test(akteur, projekt)
    assert testdienst.warnung(projekt) == ""
    tests_liste.lauf_beginnen(akteur, t, laufkennung="synth-a-20261229-010203")
    # Noch nie abgeholt: Die Abholung ist nicht eingerichtet.
    assert "noch nie" in testdienst.warnung(projekt)
    stand(letzter_abruf=timezone.now().isoformat())
    assert testdienst.warnung(projekt) == ""
    alt = timezone.now() - timedelta(minutes=30)
    stand(letzter_abruf=alt.isoformat(), fehler="nicht erreichbar")
    text = testdienst.warnung(projekt)
    assert f"{timezone.localtime(alt):%d.%m.%Y %H:%M}" in text and "nicht erreichbar" in text
    stand(letzter_abruf="kaputt")
    assert testdienst.warnung(projekt)


def test_warnung_nennt_laeufe_die_nicht_einzutragen_waren(akteur, projekt, projekt_b, stand):
    _test(akteur, projekt)
    token = "ghp_" + "c" * 36
    gruende = [
        f"synth-a-20261229-01020{i}: Den Test T-{i}\n{token} gibt es nicht." for i in range(5)
    ]
    stand(letzter_abruf=timezone.now().isoformat(), uebergangen={"synth-a": gruende})
    text = testdienst.warnung(projekt)
    assert "synth-a-20261229-010202: Den Test T-2" in text and "und 2 weitere" in text
    assert token not in text and "\n" not in text
    assert testdienst.warnung(projekt_b) == ""
    for kaputt in ("kaputt", {"synth-a": 2}, {"synth-a": []}):
        stand(letzter_abruf=timezone.now().isoformat(), uebergangen=kaputt)
        assert testdienst.warnung(projekt) == ""


def test_fremder_fehlertext_wird_bereinigt_und_zitiert(akteur, projekt, stand):
    t = _test(akteur, projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung="synth-a-20261229-010203")
    token = "ghp_" + "b" * 36
    stand(fehler=f"Zeile eins {token}\nZeile zwei")
    text = testdienst.warnung(projekt)
    assert token not in text and "\n" not in text and "gemeldet wurde: „Zeile eins" in text


def test_warnung_steht_im_kasten_und_in_der_testliste(
    owner_client, client, akteur, projekt, bindung, stand
):
    t = _test(akteur, projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung="synth-a-20261229-010203")
    stand(letzter_abruf=(timezone.now() - timedelta(hours=1)).isoformat(), fehler="kein Weg")
    seite = owner_client.get(
        reverse("projekt_detail", kwargs={"kennung": projekt.kennung})
    ).content.decode()
    assert "Testserver" in seite and "kein Weg" in seite
    fehler, daten = _werkzeug(client, bindung.klartext, "kipm_tests", fred_sagte=None)
    assert not fehler and "kein Weg" in daten["testserver"]


# --- Nahtstelle: Leseprogramm des Testservers bis zum Eintrag -------------------------------------

LESEN = Path(__file__).resolve().parents[2] / "05-Testdienst" / "vm" / "lesen.py"


@pytest.mark.skipif(not LESEN.exists(), reason="05-Testdienst liegt nicht im öffentlichen Spiegel")
def test_was_der_testserver_schreibt_kommt_beim_test_an(akteur, projekt, tmp_path, capsys):
    """Die Dateien, wie sie der Testdienst ablegt, durch das echte Leseprogramm bis in die Liste."""
    for name, ausgang, rueckgabe in (("010000", "fehlgeschlagen", 1), ("020000", "bestanden", 0)):
        lauf = tmp_path / f"synth-a-20261220-{name}"
        lauf.mkdir()
        auftrag = {"projekt": "synth-a", "test": "T-1", "stand": STAND, "befehl": ["python", "x y"]}
        ergebnis = auftrag | {
            "kennung": lauf.name,
            "ausgang": ausgang,
            "rueckgabe": rueckgabe,
            "beginn": f"2026-12-20T{name[:2]}:00:00Z",
            "ende": f"2026-12-20T{name[:2]}:09:00Z",
            "uebersprungen": ["test_a (3 Tests): nur Windows"],
            "uebersprungen_zahl": 3,
        }
        (lauf / "auftrag.json").write_text(json.dumps(auftrag), encoding="utf-8")
        (lauf / "ergebnis.json").write_text(json.dumps(ergebnis), encoding="utf-8")
        (lauf / "protokoll.txt").write_text(f"ERGEBNIS: {rueckgabe}\n", encoding="utf-8")
    t = _test(akteur, projekt)
    Test.objects.filter(pk=t.pk).update(geaendert_am=timezone.now() - timedelta(days=365))
    spec = importlib.util.spec_from_file_location("lesen", LESEN)
    assert spec is not None and spec.loader is not None
    lesen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lesen)
    assert lesen.main("laeufe synth-a", tmp_path) == 0
    assert _eintragen(capsys.readouterr().out) == {"eingetragen": 2, "uebergangen": {}}
    rot, gruen = Testlauf.objects.order_by("pk")
    assert (rot.ausgang, rot.rueckgabe, rot.ausgabe) == ("fehlgeschlagen", 1, "ERGEBNIS: 1")
    assert (gruen.ausgang, gruen.stand, gruen.befehl) == ("bestanden", STAND, "python 'x y'")
    assert (
        gruen.uebersprungen == ["test_a (3 Tests): nur Windows"] and gruen.uebersprungen_zahl == 3
    )
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN
