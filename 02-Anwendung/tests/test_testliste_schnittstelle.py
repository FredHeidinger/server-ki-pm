"""KIPM-53 (Testliste 4/9): fünf Werkzeuge für die KIs.

``kipm_tests`` liest; ``kipm_test_anlegen`` und ``kipm_test_aendern`` gelten nur mit Freds Worten;
``kipm_test_beginnen`` und ``kipm_test_ergebnis`` melden einen Lauf ohne sie, wie die Arbeit an
einem Auftrag. Die Regeln stehen in ``steuerung/tests_liste.py``; ``api.py`` und ``mcp.py`` reichen
nur durch.
"""

import json
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from steuerung import dienst, mcp, stufenregeln, tests_liste
from steuerung.models import AnfrageKennung, Ereignis, Test, Testlauf
from tests.conftest import am_pc
from tests.test_fred_bestaetigung import _abbild
from tests.test_mcp import _werkzeug

pytestmark = pytest.mark.django_db

FUENF = {
    "kipm_tests",
    "kipm_test_anlegen",
    "kipm_test_aendern",
    "kipm_test_beginnen",
    "kipm_test_ergebnis",
}
LAUF = {"befehl": "uv run pytest tests/durchgang", "stand": "abc1234"}


@pytest.fixture
def pc_zugang(akteur):
    b, schluessel = dienst.bindung_anlegen(akteur, None, name="Claude Code auf Freds PC")
    b.klartext = schluessel
    return b


def _gut(client, schluessel, werkzeug, **argumente) -> dict:
    fehler, daten = _werkzeug(client, schluessel, werkzeug, **argumente)
    assert not fehler, (werkzeug, daten)
    return daten


def _abgelehnt(client, schluessel, werkzeug, **argumente) -> str:
    fehler, daten = _werkzeug(client, schluessel, werkzeug, **argumente)
    assert fehler, (werkzeug, daten)
    return daten["fehler"]


def _fachlich() -> dict:
    """Alle fachlichen Zeilen. Die Anfragekennungen zählen nicht dazu: Der Wiederholungsschutz
    hält auch eine abgelehnte Anfrage mit ihrer Antwort fest."""
    return {k: v for k, v in _abbild().items() if k != AnfrageKennung._meta.label}


def _vorhanden(akteur, projekt, **mehr) -> Test:
    return tests_liste.anlegen(
        akteur, projekt, name="Durchgang Rechnung", ausfuehrung="uv run pytest", **am_pc(mehr)
    )


# --- Kriterium 1: jedes der fünf Werkzeuge ist über MCP aufrufbar -------------------------------


def test_katalog_nennt_die_fuenf_werkzeuge():
    katalog = {w["name"]: w["inputSchema"] for w in mcp.werkzeugliste()}
    assert FUENF <= set(katalog)
    assert "fred_sagte" in katalog["kipm_test_aendern"]["required"]
    # Einen neuen Test trägt auch ein freigegebener Auftrag (KIPM-72, tests/test_testliste_selbst.py).
    assert "fred_sagte" in katalog["kipm_test_anlegen"]["properties"]
    for name in ("kipm_tests", "kipm_test_beginnen", "kipm_test_ergebnis"):
        assert "fred_sagte" not in katalog[name]["properties"], name
    assert set(katalog["kipm_test_anlegen"]["required"]) == {"name", "ausfuehrung"}
    assert set(katalog["kipm_test_aendern"]["required"]) == {"test", "revision", "fred_sagte"}
    assert katalog["kipm_test_beginnen"]["required"] == ["test"]
    # Der Lauf ist Pflicht: Ohne ihn schlösse ein spätes Ergebnis den Lauf eines anderen ab.
    assert set(katalog["kipm_test_ergebnis"]["required"]) == {
        "test",
        "lauf",
        "ausgang",
        "befehl",
        "stand",
    }
    assert katalog["kipm_test_ergebnis"]["properties"]["lauf"]["type"] == "integer"
    for name in FUENF - {"kipm_tests"}:
        assert "anfrage_kennung" in katalog[name]["properties"], name


def test_ablauf_ueber_mcp_mit_dem_projektschluessel(client, projekt, bindung):
    s = bindung.klartext

    neu = _gut(
        client,
        s,
        "kipm_test_anlegen",
        name="Durchgang Rechnung",
        ausfuehrung="uv run pytest tests/durchgang",
        beschreibung="Angebot bis Rechnung",
        module=["kern"],
        arbeitsorte=["repo"],
        pfadmuster=["src/rechnung/**"],
        ort="pc",
        ort_grund="braucht Windows",
    )["test"]
    assert neu["kennung"] == "T-1" and neu["zustand"] == "faellig" and neu["revision"] == 1
    assert neu["module"] == ["kern"] and neu["arbeitsorte"] == ["repo"]
    assert neu["pfadmuster"] == ["src/rechnung/**"] and neu["art"] == "automatisch"
    assert neu["letzter_lauf"] is None

    liste = _gut(client, s, "kipm_tests", fred_sagte=None)["tests"]
    assert [t["kennung"] for t in liste] == ["T-1"] and liste[0] == neu

    geaendert = _gut(
        client, s, "kipm_test_aendern", test="T-1", revision=1, name="Durchgang Angebot"
    )["test"]
    assert geaendert["name"] == "Durchgang Angebot" and geaendert["revision"] == 2

    beginn = _gut(client, s, "kipm_test_beginnen", test="t-1", fred_sagte=None)
    lauf = beginn["lauf"]
    assert isinstance(lauf, int) and beginn["test"]["zustand"] == "laeuft"
    assert beginn["test"]["letzter_lauf"]["lauf"] == lauf
    assert beginn["test"]["letzter_lauf"]["ausgang"] == "laeuft"

    fertig = _gut(
        client,
        s,
        "kipm_test_ergebnis",
        test="T-1",
        lauf=lauf,
        ausgang="bestanden",
        ausgabe="12 passed",
        fred_sagte=None,
        **LAUF,
    )
    assert fertig["lauf"] == lauf and fertig["test"]["zustand"] == "bestanden"
    letzter = fertig["test"]["letzter_lauf"]
    assert letzter["ausgang"] == "bestanden" and letzter["stand"] == "abc1234"
    assert letzter["befehl"] == LAUF["befehl"] and letzter["gemeldet_von"] == "Chat A"
    assert letzter["beendet"] is not None

    einzeln = _gut(client, s, "kipm_tests", test="T-1", fred_sagte=None)["test"]
    assert einzeln["zustand"] == "bestanden" and len(einzeln["laeufe"]) == 1
    assert einzeln["laeufe"][0]["ausgabe"] == "12 passed"

    weg = _gut(
        client,
        s,
        "kipm_test_aendern",
        test="T-1",
        revision=2,
        nicht_mehr_gebraucht=True,
        grund="Der Durchgang entfällt.",
    )["test"]
    assert weg["zustand"] == "nicht_mehr_gebraucht" and weg["grund"] == "Der Durchgang entfällt."
    assert Test.objects.count() == 1 and Testlauf.objects.count() == 1  # nichts gelöscht


def test_pc_zugang_nennt_das_projekt(client, projekt, pc_zugang):
    s = pc_zugang.klartext
    assert "Welches Projekt" in _abgelehnt(
        client, s, "kipm_test_anlegen", name="Ohne Projekt", ausfuehrung="x"
    )
    neu = _gut(
        client,
        s,
        "kipm_test_anlegen",
        projekt=projekt.kennung,
        name="Von Hand prüfen",
        ausfuehrung="Rechnung öffnen, Summe vergleichen",
        art="hand",
    )["test"]
    assert neu["kennung"] == "T-1" and neu["art"] == "hand" and neu["module"] == []
    assert Test.objects.get().projekt == projekt
    assert [
        t["kennung"]
        for t in _gut(client, s, "kipm_tests", projekt=projekt.kennung, fred_sagte=None)["tests"]
    ] == ["T-1"]


def test_schnittstelle_ohne_mcp(projekt, bindung, akteur):
    _vorhanden(akteur, projekt)
    c = Client(headers={"Authorization": f"Bearer {bindung.klartext}"})
    antwort = c.get("/api/tests/")
    assert antwort.status_code == 200 and antwort.json()["tests"][0]["kennung"] == "T-1"
    antwort = c.post(
        "/api/tests/anlegen/",
        data=json.dumps({"name": "Nicht anlegen", "ausfuehrung": "x", "anfrage_kennung": "d1"}),
        content_type="application/json",
    )
    assert antwort.status_code == 400 and "Frag Fred zuerst" in antwort.json()["fehler"]
    assert c.post("/api/tests/").status_code == 405
    assert c.get("/api/tests/beginnen/").status_code == 405
    assert Test.objects.count() == 1


# --- Kriterium 2: mit und ohne Freds Worte ------------------------------------------------------


def test_anlegen_und_aendern_ohne_freds_worte_abgelehnt(client, akteur, projekt, bindung):
    t = _vorhanden(akteur, projekt)
    vorher = _abbild()

    for werkzeug, argumente in (
        ("kipm_test_anlegen", {"name": "Zweiter", "ausfuehrung": "uv run pytest"}),
        ("kipm_test_aendern", {"test": "T-1", "revision": 1, "name": "Anders"}),
        (
            "kipm_test_aendern",
            {"test": "T-1", "revision": 1, "nicht_mehr_gebraucht": True, "grund": "entfällt"},
        ),
    ):
        for worte in (None, "", "   "):
            meldung = _abgelehnt(client, bindung.klartext, werkzeug, fred_sagte=worte, **argumente)
            assert "Frag Fred zuerst" in meldung, (werkzeug, worte)

    assert _abbild() == vorher
    t.refresh_from_db()
    assert t.name == "Durchgang Rechnung" and t.zustand == Test.FAELLIG


def test_mit_freds_worten_stehen_sie_im_verlauf(client, projekt, bindung):
    worte = "Ja, leg den Test so an."
    _gut(
        client,
        bindung.klartext,
        "kipm_test_anlegen",
        name="Durchgang",
        ausfuehrung="uv run pytest",
        fred_sagte=worte,
    )
    _gut(
        client,
        bindung.klartext,
        "kipm_test_aendern",
        test="T-1",
        revision=1,
        ausfuehrung="uv run pytest tests/durchgang",
        fred_sagte=worte,
    )
    ereignisse = Ereignis.objects.filter(objekt_typ="Test", objekt_kennung="T-1")
    assert ereignisse.count() == 2
    assert all(f"Fred sagte: „{worte}“" in e.anlass for e in ereignisse)


def test_kein_anlegen_oder_aendern_ueber_ein_gespeichertes_recht(
    client, akteur, projekt, pc_zugang
):
    """Das Automatik-Recht „Anlegen und planen“ gilt für Aufträge, nicht für die Testliste."""
    stufenregeln.erteilen(
        akteur,
        projekt,
        zugang=pc_zugang,
        anlegen=True,
        stufe_a=False,
        stufe_b=False,
        gueltig_bis=timezone.now() + timedelta(days=7),
    )
    _vorhanden(akteur, projekt)
    s, p = pc_zugang.klartext, projekt.kennung

    # Gegenprobe: Für Aufträge trägt das Recht.
    _gut(client, s, "kipm_auftrag_anlegen", projekt=p, titel="Mit Recht", text="b", fred_sagte=None)
    assert "Frag Fred zuerst" in _abgelehnt(
        client, s, "kipm_test_anlegen", projekt=p, name="Zweiter", ausfuehrung="x", fred_sagte=None
    )
    aendern = {"projekt": p, "test": "T-1", "revision": 1, "name": "Anders", "fred_sagte": None}
    assert "Frag Fred zuerst" in _abgelehnt(client, s, "kipm_test_aendern", **aendern)
    assert Test.objects.count() == 1 and Test.objects.get().name == "Durchgang Rechnung"


def test_beginnen_und_ergebnis_gelten_ohne_freds_worte(client, akteur, projekt, bindung):
    _vorhanden(akteur, projekt)
    s = bindung.klartext

    lauf = _gut(client, s, "kipm_test_beginnen", test="T-1", fred_sagte=None)["lauf"]
    daten = _gut(
        client,
        s,
        "kipm_test_ergebnis",
        test="T-1",
        lauf=lauf,
        ausgang="fehlgeschlagen",
        fred_sagte=None,
        **LAUF,
    )

    assert daten["test"]["zustand"] == "fehlgeschlagen"
    eintrag = Testlauf.objects.get()
    assert eintrag.pk == lauf and eintrag.ausgang == Testlauf.FEHLGESCHLAGEN
    assert eintrag.bindung == bindung and eintrag.gemeldet_von == "Chat A"
    ereignisse = Ereignis.objects.filter(objekt_typ="Test", objekt_kennung="T-1").order_by("id")
    assert [e.ereignis for e in ereignisse][-2:] == ["Testlauf begonnen", "Test fehlgeschlagen"]
    assert not any("Fred sagte" in e.anlass for e in list(ereignisse)[-2:])


def test_lesen_schreibt_nichts(client, akteur, projekt, bindung):
    t = _vorhanden(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t)
    Testlauf.objects.filter(pk=lauf.pk).update(
        begonnen_am=timezone.now() - timedelta(hours=dienst.STILL_STUNDEN + 1)
    )
    vorher, kennungen = _abbild(), AnfrageKennung.objects.count()

    liste = _gut(client, bindung.klartext, "kipm_tests", fred_sagte=None)["tests"]
    einzeln = _gut(client, bindung.klartext, "kipm_tests", test="T-1", fred_sagte=None)["test"]

    # Vier Stunden ohne Ergebnis: die Antwort weist „fällig“ aus, gespeichert bleibt „läuft“.
    assert liste[0]["zustand"] == "faellig" and einzeln["zustand"] == "faellig"
    assert liste[0]["letzter_lauf"]["ausgang"] == "laeuft"
    assert liste[0]["faellig_seit"] is None  # darum nennt die Beschreibung diesen Fall eigens
    schild = next(w["description"] for w in mcp.werkzeugliste() if w["name"] == "kipm_tests")
    assert "ohne Ergebnis" in schild
    assert _abbild() == vorher and AnfrageKennung.objects.count() == kennungen
    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT


# --- Kriterium 3: Wiederholung wirkt einmal, fremde Projekte bleiben unsichtbar -----------------


def test_wiederholung_mit_derselben_kennung_wirkt_nur_einmal(client, projekt, bindung):
    s = bindung.klartext
    anlegen = am_pc({"name": "Durchgang", "ausfuehrung": "uv run pytest"})
    anlegen["anfrage_kennung"] = "t-anlegen"

    erste = _gut(client, s, "kipm_test_anlegen", **anlegen)
    zweite = _gut(client, s, "kipm_test_anlegen", **anlegen)
    assert zweite["wiederholt"] is True and zweite["test"] == erste["test"]
    assert Test.objects.count() == 1
    # Dieselbe Kennung mit anderem Inhalt ist keine Wiederholung.
    assert "anderem Inhalt" in _abgelehnt(
        client, s, "kipm_test_anlegen", **{**anlegen, "name": "Anderer"}
    )

    aendern = {"test": "T-1", "revision": 1, "name": "Umbenannt", "anfrage_kennung": "t-aendern"}
    _gut(client, s, "kipm_test_aendern", **aendern)
    assert _gut(client, s, "kipm_test_aendern", **aendern)["wiederholt"] is True
    assert Test.objects.get().revision == 2

    beginn = {"test": "T-1", "anfrage_kennung": "t-beginn", "fred_sagte": None}
    lauf = _gut(client, s, "kipm_test_beginnen", **beginn)["lauf"]
    nochmal = _gut(client, s, "kipm_test_beginnen", **beginn)
    assert nochmal["wiederholt"] is True and nochmal["lauf"] == lauf
    assert Testlauf.objects.count() == 1
    # Ohne die Kennung wäre es ein zweiter Beginn und damit abgelehnt.
    assert "läuft schon" in _abgelehnt(client, s, "kipm_test_beginnen", test="T-1", fred_sagte=None)

    ergebnis = {
        "test": "T-1",
        "lauf": lauf,
        "ausgang": "bestanden",
        "anfrage_kennung": "t-ergebnis",
        "fred_sagte": None,
        **LAUF,
    }
    _gut(client, s, "kipm_test_ergebnis", **ergebnis)
    assert _gut(client, s, "kipm_test_ergebnis", **ergebnis)["wiederholt"] is True
    ereignisse = Ereignis.objects.filter(objekt_typ="Test", objekt_kennung="T-1")
    assert ereignisse.filter(ereignis="Test bestanden").count() == 1
    assert ereignisse.filter(ereignis="Testlauf begonnen").count() == 1
    assert Testlauf.objects.get().ausgang == Testlauf.BESTANDEN


def test_projektschluessel_sieht_nur_tests_seines_projekts(
    client, akteur, projekt, projekt_b, bindung, bindung_b
):
    fremd = _vorhanden(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(akteur, fremd)
    vorher = _fachlich()
    b = bindung_b.klartext

    # Auch wer das fremde Projekt nennt, bleibt in seinem eigenen.
    for zusatz in ({}, {"projekt": projekt.kennung}):
        assert _gut(client, b, "kipm_tests", fred_sagte=None, **zusatz)["tests"] == []
        assert _abgelehnt(client, b, "kipm_tests", test="T-1", fred_sagte=None, **zusatz) == (
            "Nicht gefunden."
        )
        assert _abgelehnt(
            client, b, "kipm_test_aendern", test="T-1", revision=1, name="Gekapert", **zusatz
        ) == ("Nicht gefunden.")
        assert _abgelehnt(
            client, b, "kipm_test_beginnen", test="T-1", fred_sagte=None, **zusatz
        ) == ("Nicht gefunden.")
        assert _abgelehnt(
            client,
            b,
            "kipm_test_ergebnis",
            test="T-1",
            lauf=lauf.pk,
            ausgang="bestanden",
            fred_sagte=None,
            **LAUF,
            **zusatz,
        ) == ("Nicht gefunden.")
    assert _fachlich() == vorher

    # Ein eigener Test bekommt die eigene Nummer 1; der Lauf des fremden T-1 bleibt unerreichbar.
    angaben = am_pc({"name": "Eigener", "ausfuehrung": "make test"})
    eigen = _gut(client, b, "kipm_test_anlegen", **angaben)["test"]
    assert eigen["kennung"] == "T-1" and Test.objects.get(projekt=projekt_b).name == "Eigener"
    assert [t["name"] for t in _gut(client, b, "kipm_tests", fred_sagte=None)["tests"]] == [
        "Eigener"
    ]
    eigener_lauf = _gut(client, b, "kipm_test_beginnen", test="T-1", fred_sagte=None)["lauf"]
    assert eigener_lauf != lauf.pk
    assert _abgelehnt(
        client,
        b,
        "kipm_test_ergebnis",
        test="T-1",
        lauf=lauf.pk,
        ausgang="bestanden",
        fred_sagte=None,
        **LAUF,
    ) == ("Nicht gefunden.")
    lauf.refresh_from_db()
    assert lauf.ausgang == Testlauf.LAEUFT
    assert [
        t["name"] for t in _gut(client, bindung.klartext, "kipm_tests", fred_sagte=None)["tests"]
    ] == ["Durchgang Rechnung"]


# --- Angaben, die der Dienst oder die Schnittstelle ablehnt ------------------------------------


@pytest.mark.parametrize(
    "lauf",
    [True, False, 2.9, "abc", "1.0", [1], {"lauf": 1}, 0, -3, 2**63, "9" * 5000, float("inf")],
)
def test_ergebnis_liest_die_laufnummer_streng_als_ganze_zahl(
    client, akteur, projekt, bindung, lauf
):
    t = _vorhanden(akteur, projekt)
    begonnen = tests_liste.lauf_beginnen(akteur, t)
    assert begonnen.pk == 1  # sonst bewiese „True wird nicht als 1 gelesen“ nichts

    meldung = _abgelehnt(
        client,
        bindung.klartext,
        "kipm_test_ergebnis",
        test="T-1",
        lauf=lauf,
        ausgang="bestanden",
        fred_sagte=None,
        **LAUF,
    )

    assert "ganze Zahl" in meldung
    begonnen.refresh_from_db()
    assert begonnen.ausgang == Testlauf.LAEUFT


def test_ergebnis_ohne_lauf_befehl_stand_oder_ausgang_abgelehnt(client, akteur, projekt, bindung):
    t = _vorhanden(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t).pk
    voll = {"test": "T-1", "lauf": lauf, "ausgang": "bestanden", "fred_sagte": None, **LAUF}

    for fehlt, wort in (
        ("lauf", "Der Lauf fehlt"),
        ("befehl", "Befehl"),
        ("stand", "Stand"),
        ("ausgang", "Ausgang"),
    ):
        argumente = {k: v for k, v in voll.items() if k != fehlt}
        argumente["fred_sagte"] = None
        assert wort in _abgelehnt(client, bindung.klartext, "kipm_test_ergebnis", **argumente)
    assert "Nicht gefunden." == _abgelehnt(
        client, bindung.klartext, "kipm_test_ergebnis", **{**voll, "lauf": lauf + 50}
    )
    # Die Nummer als Ziffernfolge gilt; manche Programme senden Zahlen als Text.
    assert (
        _gut(client, bindung.klartext, "kipm_test_ergebnis", **{**voll, "lauf": str(lauf)})["test"][
            "zustand"
        ]
        == "bestanden"
    )


def test_fehlerhafte_angaben_werden_abgelehnt_statt_abzustuerzen(client, akteur, projekt, bindung):
    _vorhanden(akteur, projekt)
    s = bindung.klartext
    vorher = _fachlich()

    def nein(werkzeug, **argumente):
        return _abgelehnt(client, s, werkzeug, **argumente)

    assert "Name" in nein("kipm_test_anlegen", ausfuehrung="x")
    assert "Ausführung" in nein("kipm_test_anlegen", name="Ohne Ausführung")
    for art in (["hand"], "manuell", 5):
        assert "Art" in nein("kipm_test_anlegen", name="N", ausfuehrung="x", art=art)
    assert "Liste" in nein("kipm_test_anlegen", name="N", ausfuehrung="x", module=5)
    assert "Nicht gefunden." == nein(
        "kipm_test_anlegen", name="N", ausfuehrung="x", module=["gibt-es-nicht"]
    )
    for test in (None, "", "T-99", "X-1", 5.5, ["T-1"]):
        argumente = {"revision": 1, "name": "Anders"} | ({} if test is None else {"test": test})
        assert "Nicht gefunden." == nein("kipm_test_aendern", **argumente), test
        assert "Nicht gefunden." == nein("kipm_test_beginnen", fred_sagte=None, **argumente), test
    assert "revision" in nein("kipm_test_aendern", test="T-1", name="Anders")
    assert "revision" in nein("kipm_test_aendern", test="T-1", revision="neu", name="Anders")
    # JSON kennt 1e999; daraus wird „unendlich“, das sich nicht in eine ganze Zahl wandeln lässt.
    assert "revision" in nein("kipm_test_aendern", test="T-1", revision=float("inf"), name="Anders")
    assert "geändert" in nein("kipm_test_aendern", test="T-1", revision=7, name="Anders")
    assert "Grund fehlt" in nein(
        "kipm_test_aendern", test="T-1", revision=1, nicht_mehr_gebraucht=True
    )
    # Außer Betrieb setzen ist ein eigener Schritt, nicht die Zugabe zu einer anderen Änderung.
    assert "ohne weitere Angaben" in nein(
        "kipm_test_aendern",
        test="T-1",
        revision=1,
        nicht_mehr_gebraucht=True,
        grund="entfällt",
        name="Anders",
    )
    assert _fachlich() == vorher


def test_aendern_laesst_weggelassenes_stehen_und_leert_mit_leerer_liste(
    client, akteur, projekt, bindung
):
    _vorhanden(akteur, projekt, module=["kern"], pfadmuster=["src/**"])
    s = bindung.klartext

    t = _gut(client, s, "kipm_test_aendern", test="T-1", revision=1, beschreibung="Neu")["test"]
    assert t["module"] == ["kern"] and t["pfadmuster"] == ["src/**"] and t["revision"] == 2
    assert t["beschreibung"] == "Neu"

    t = _gut(client, s, "kipm_test_aendern", test="T-1", revision=2, module=[], pfadmuster=[])[
        "test"
    ]
    assert t["module"] == [] and t["pfadmuster"] == [] and t["revision"] == 3
    # nicht_mehr_gebraucht=false ist keine Anweisung: Es ändert sich nur das Genannte.
    t = _gut(
        client,
        s,
        "kipm_test_aendern",
        test="T-1",
        revision=3,
        nicht_mehr_gebraucht=False,
        art="hand",
    )["test"]
    assert t["art"] == "hand" and t["zustand"] == "faellig"
