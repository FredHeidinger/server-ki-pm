"""KIPM-54 (Testliste 5/9): KI-PM erinnert die KIs an Tests.

In den Antworten, die eine KI ohnehin liest, steht unter ``tests``, was sie zur Testliste wissen
muss: beim Anlegen und Planen die Liste mit der Frage, beim Übernehmen die Tests des Auftrags, beim
Ergebnis die fälligen Tests mit Ausführung. Ein fehlgeschlagenes Testergebnis trägt unter
``hinweis`` die Aufforderung, Fred ein Issue vorzuschlagen. Der Sitzungsstart steht in
``tests/test_sitzungsstart.py``. Die Regeln stehen in ``steuerung/tests_liste.py``; ``api.py``
reicht nur durch.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from steuerung import akte, dienst, tests_liste
from steuerung.models import Auftrag, Modul, Test, Testlauf
from tests.conftest import am_pc, arbeitspaket
from tests.test_mcp import _werkzeug

pytestmark = pytest.mark.django_db

FELDER = {"vorhanden", "hinweis", "liste", "weitere"}
EINTRAG = {
    "kennung",
    "name",
    "art",
    "ort",
    "zustand",
    "module",
    "arbeitsorte",
    "pfadmuster",
    "faellig_seit",
    "faellig_grund",
    "letzter_lauf",
}
OHNE_LISTE = "Dieses Projekt hat noch keine Testliste"
LAUF = {"befehl": "uv run pytest tests/durchgang", "stand": "abc1234"}
CODE = ["src/auth/login.py@abc1234"]


@pytest.fixture
def pc_zugang(akteur):
    b, schluessel = dienst.bindung_anlegen(akteur, None, name="Claude Code auf Freds PC")
    b.klartext = schluessel
    return b


def _gut(client, schluessel, werkzeug, **argumente) -> dict:
    fehler, daten = _werkzeug(client, schluessel, werkzeug, **argumente)
    assert not fehler, (werkzeug, daten)
    return daten


def _test(akteur, projekt, name, zustand=Test.BESTANDEN, **mehr) -> Test:
    """Ein Test, der schon bestanden hat: nur so zeigt sich, was ein Ergebnis fällig macht."""
    mehr.setdefault("ausfuehrung", "uv run pytest tests/durchgang")
    t = tests_liste.anlegen(akteur, projekt, name=name, **am_pc(mehr))
    if zustand != Test.FAELLIG:
        Test.objects.filter(pk=t.pk).update(zustand=zustand, faellig_seit=None, faellig_grund="")
        t.refresh_from_db()
    return t


def _liste(akteur, projekt) -> dict[str, Test]:
    """Kern (Modul des Auftrags), Rand (anderes Modul), ganzes Projekt, nur Pfadmuster und ein
    Test, der nicht mehr gebraucht wird."""
    Modul.objects.create(projekt=projekt, kennung="rand", name="Rand")
    tests = {
        "kern": _test(akteur, projekt, "Durchgang Kern", module=["kern"]),
        "rand": _test(akteur, projekt, "Durchgang Rand", module=["rand"]),
        "alles": _test(akteur, projekt, "Ganzes Projekt"),
        "muster": _test(akteur, projekt, "Rechnung", pfadmuster=["src/rechnung/**"]),
        "weg": _test(akteur, projekt, "Alt"),
    }
    tests_liste.nicht_mehr_gebraucht(
        akteur, tests["weg"], erwartete_revision=1, grund="Der Durchgang entfällt."
    )
    return tests


def _in_arbeit(akteur, projekt, bindung, **paket) -> Auftrag:
    auftrag = arbeitspaket(akteur, projekt, **paket)
    dienst.auftrag_freigeben(akteur, auftrag)
    auftrag.refresh_from_db()
    dienst.auftrag_uebernehmen(dienst.Akteur.aus_bindung(bindung), auftrag, auftrag.revision_nr)
    auftrag.refresh_from_db()
    return auftrag


def _ergebnis(client, bindung, auftrag, **mehr) -> dict:
    argumente = {
        "auftrag": auftrag.nummer,
        "revision": auftrag.revision_nr,
        "zusammenfassung": "Umgesetzt.",
        "dateien": CODE,
        "pruefungen": ["pytest: grün"],
        "fred_sagte": None,
    } | mehr
    return _gut(client, bindung.klartext, "kipm_ergebnis", **argumente)


def _kennungen(tests: dict) -> list[str]:
    return [e["kennung"] for e in tests["liste"]]


# --- Anlegen und Planen: die Testliste und die Frage ----------------------------------------------


def test_anlegen_ohne_testliste_nennt_die_fehlende_liste(client, projekt, bindung):
    daten = _gut(client, bindung.klartext, "kipm_auftrag_anlegen", titel="Neu", text="b")

    assert daten["auftrag"]["titel"] == "Neu"
    assert set(daten["tests"]) == FELDER
    assert daten["tests"]["vorhanden"] == 0 and daten["tests"]["liste"] == []
    assert OHNE_LISTE in daten["tests"]["hinweis"]
    assert "kipm_test_anlegen" in daten["tests"]["hinweis"]


def test_anlegen_nennt_die_testliste_und_die_frage(client, akteur, projekt, bindung):
    tests = _liste(akteur, projekt)

    daten = _gut(client, bindung.klartext, "kipm_auftrag_anlegen", titel="Neu", text="b")["tests"]

    assert set(daten) == FELDER and daten["vorhanden"] == 4 and daten["weitere"] == 0
    # Die ganze Liste nach Nummer, ohne den nicht mehr gebrauchten Test.
    assert _kennungen(daten) == [tests[n].kennung for n in ("kern", "rand", "alles", "muster")]
    for eintrag in daten["liste"]:
        assert set(eintrag) == EINTRAG
    assert daten["liste"][0] == {
        "kennung": "T-1",
        "name": "Durchgang Kern",
        "art": "automatisch",
        "ort": "pc",
        "zustand": "bestanden",
        "module": ["kern"],
        "arbeitsorte": [],
        "pfadmuster": [],
        "faellig_seit": None,
        "faellig_grund": "",
        "letzter_lauf": None,
    }
    assert daten["liste"][3]["pfadmuster"] == ["src/rechnung/**"]
    for wort in ("berührt", "Fehlt", "überholt", "Fred"):
        assert wort in daten["hinweis"], wort
    assert OHNE_LISTE not in daten["hinweis"]
    # Die Regel steht im Dienst der Testliste; die Schnittstelle reicht sie nur durch.
    assert daten == tests_liste.fuer_planung(projekt)


def test_planen_nennt_die_testliste_und_die_frage(client, akteur, projekt, pc_zugang):
    auftrag = arbeitspaket(akteur, projekt)
    s, p = pc_zugang.klartext, projekt.kennung

    ohne = _gut(client, s, "kipm_planen", projekt=p, auftrag=auftrag.nummer, ziel="Neues Ziel")
    assert OHNE_LISTE in ohne["tests"]["hinweis"] and ohne["tests"]["vorhanden"] == 0

    tests = _liste(akteur, projekt)
    daten = _gut(client, s, "kipm_planen", projekt=p, auftrag=auftrag.nummer, ziel="Drittes Ziel")

    assert daten["auftrag"]["ziel"] == "Drittes Ziel"
    assert set(daten["tests"]) == FELDER and daten["tests"]["vorhanden"] == 4
    assert _kennungen(daten["tests"]) == [
        tests[n].kennung for n in ("kern", "rand", "alles", "muster")
    ]
    for wort in ("berührt", "Fehlt", "überholt"):
        assert wort in daten["tests"]["hinweis"], wort
    assert daten["tests"] == tests_liste.fuer_planung(projekt)


def test_hinweis_zeigt_den_zustand_fuer_die_anzeige(client, akteur, projekt, bindung):
    """Vier Stunden ohne Ergebnis: die Antwort weist „fällig“ aus, wie ``kipm_tests``."""
    t = _test(akteur, projekt, "Durchgang")
    lauf = tests_liste.lauf_beginnen(akteur, t)
    Testlauf.objects.filter(pk=lauf.pk).update(
        begonnen_am=timezone.now() - timedelta(hours=dienst.STILL_STUNDEN + 1)
    )

    daten = _gut(client, bindung.klartext, "kipm_auftrag_anlegen", titel="Neu", text="b")["tests"]

    (eintrag,) = daten["liste"]
    assert eintrag["zustand"] == "faellig"
    # Ein Testergebnis nennt immer seine Laufnummer; hier der Lauf, der ohne Ergebnis blieb.
    assert eintrag["letzter_lauf"] == {
        "lauf": lauf.pk,
        "ausgang": "laeuft",
        "stand": "",
        "ungesichert": False,
        "beendet": None,
    }
    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT


# --- Übernehmen: die Tests, die zum Auftrag gehören ----------------------------------------------


def test_uebernehmen_nennt_die_tests_des_auftrags(client, akteur, projekt, bindung, freigegeben):
    tests = _liste(akteur, projekt)
    assert freigegeben.modul.kennung == "kern"

    daten = _gut(
        client,
        bindung.klartext,
        "kipm_uebernehmen",
        auftrag=freigegeben.nummer,
        revision=freigegeben.revision_nr,
        fred_sagte=None,
    )

    assert daten["auftrag"]["zustand"] == Auftrag.IN_ARBEIT
    assert set(daten["tests"]) == FELDER and daten["tests"]["vorhanden"] == 4
    # Modul des Auftrags, ganzes Projekt und Pfadmuster (vor der Arbeit nicht prüfbar); nicht das
    # andere Modul und nicht der Test außer Betrieb.
    assert _kennungen(daten["tests"]) == [tests[n].kennung for n in ("kern", "alles", "muster")]
    for eintrag in daten["tests"]["liste"]:
        assert set(eintrag) == EINTRAG
    assert "gehören zu diesem Auftrag" in daten["tests"]["hinweis"]
    freigegeben.refresh_from_db()
    assert daten["tests"] == tests_liste.fuer_auftrag(freigegeben)


def test_uebernehmen_ohne_passenden_test_und_ohne_liste(
    client, akteur, projekt, bindung, freigegeben
):
    ohne = tests_liste.fuer_auftrag(freigegeben)
    assert OHNE_LISTE in ohne["hinweis"] and ohne["vorhanden"] == 0 and ohne["liste"] == []

    Modul.objects.create(projekt=projekt, kennung="rand", name="Rand")
    _test(akteur, projekt, "Durchgang Rand", module=["rand"])
    daten = _gut(
        client,
        bindung.klartext,
        "kipm_uebernehmen",
        auftrag=freigegeben.nummer,
        revision=freigegeben.revision_nr,
        fred_sagte=None,
    )["tests"]

    assert daten["vorhanden"] == 1 and daten["liste"] == []
    assert "Kein Test" in daten["hinweis"] and "Fehlt einer" in daten["hinweis"]


# --- Ergebnis: die fälligen Tests mit Ausführung --------------------------------------------------


def test_ergebnis_nennt_die_faelligen_tests_mit_ausfuehrung(client, akteur, projekt, bindung):
    tests = _liste(akteur, projekt)
    hand = _test(
        akteur, projekt, "Sichtprüfung", art="hand", ausfuehrung="Rechnung öffnen, Summe prüfen"
    )
    # Schon aus anderem Grund fällig, aber vom Auftrag nicht berührt: gehört nicht in die Antwort.
    Test.objects.filter(pk__in=[tests["rand"].pk, tests["muster"].pk]).update(
        zustand=Test.FAELLIG, faellig_seit=timezone.now(), faellig_grund="neu angelegt"
    )
    auftrag = _in_arbeit(akteur, projekt, bindung)

    daten = _ergebnis(client, bindung, auftrag)

    assert daten["auftrag"]["zustand"] == Auftrag.ERLEDIGT
    assert set(daten["tests"]) == FELDER and daten["tests"]["vorhanden"] == 5
    # Nicht das andere Modul, nicht das Pfadmuster ohne passende Datei, nicht außer Betrieb.
    assert _kennungen(daten["tests"]) == [tests["kern"].kennung, tests["alles"].kennung, "T-6"]
    for eintrag in daten["tests"]["liste"]:
        assert set(eintrag) == EINTRAG | {"ausfuehrung"}
        assert eintrag["zustand"] == "faellig"
        assert eintrag["faellig_grund"] == f"{auftrag.nummer} erledigt"
        assert eintrag["faellig_seit"] is not None
    assert daten["tests"]["liste"][0]["ausfuehrung"] == "uv run pytest tests/durchgang"
    assert daten["tests"]["liste"][2]["ausfuehrung"] == "Rechnung öffnen, Summe prüfen"
    assert daten["tests"]["liste"][2]["art"] == "hand"
    hinweis = daten["tests"]["hinweis"]
    for wort in ("jetzt", "kipm_test_beginnen", "kipm_test_ergebnis", "hand"):
        assert wort in hinweis, wort
    hand.refresh_from_db()
    assert hand.zustand == Test.FAELLIG


def test_ergebnis_nennt_auch_den_schon_faelligen_passenden_test(client, akteur, projekt, bindung):
    """Bündeln: Ein Test, der seit einem früheren Auftrag fällig ist, wird nicht neu fällig. Die
    KI, die jetzt fertig wird, muss ihn trotzdem laufen lassen."""
    _test(akteur, projekt, "Durchgang Kern", module=["kern"])
    erster = _in_arbeit(akteur, projekt, bindung, titel="Erster", umfang="a/**")
    _ergebnis(client, bindung, erster)
    zweiter = _in_arbeit(akteur, projekt, bindung, titel="Zweiter", umfang="b/**")

    daten = _ergebnis(client, bindung, zweiter)["tests"]

    (eintrag,) = daten["liste"]
    assert eintrag["kennung"] == "T-1" and eintrag["zustand"] == "faellig"
    assert eintrag["faellig_grund"] == f"{erster.nummer} erledigt"  # fällig seit dem ersten
    assert "kipm_test_beginnen" in daten["hinweis"]


@pytest.mark.parametrize(
    "mehr, zustand",
    [
        ({"dateien": ["README.md@abc1234", "docs/plan.txt@abc1234"]}, Auftrag.ERLEDIGT),
        ({"fehlgeschlagen": ["pytest: 2 fehlgeschlagen"]}, Auftrag.BLOCKIERT),
    ],
)
def test_ergebnis_ohne_faelligen_test_hat_keinen_hinweis(
    client, akteur, projekt, bindung, mehr, zustand
):
    """Nur Dokumente geändert oder der Auftrag blockiert: Es wird nichts fällig."""
    _test(akteur, projekt, "Durchgang Kern", module=["kern"])
    # Ein Test, der aus anderem Grund fällig ist, gehört nicht in die Antwort auf dieses Ergebnis.
    _test(akteur, projekt, "Schon fällig", zustand=Test.FAELLIG)
    auftrag = _in_arbeit(akteur, projekt, bindung)

    daten = _ergebnis(client, bindung, auftrag, **mehr)

    assert daten["auftrag"]["zustand"] == zustand
    assert daten["tests"] == {"vorhanden": 2, "hinweis": "", "liste": [], "weitere": 0}


def test_ergebnis_ohne_testliste_nennt_die_fehlende_liste(client, akteur, projekt, bindung):
    auftrag = _in_arbeit(akteur, projekt, bindung)
    daten = _ergebnis(client, bindung, auftrag)["tests"]
    assert daten["vorhanden"] == 0 and daten["liste"] == [] and OHNE_LISTE in daten["hinweis"]


def test_ergebnis_bei_vollstaendigem_meilenstein_nennt_alle_tests(client, akteur, projekt, bindung):
    tests = _liste(akteur, projekt)
    meilenstein = akte.meilenstein_anlegen(akteur, projekt, name="Erste Fassung")
    auftrag = arbeitspaket(akteur, projekt)
    dienst.meilenstein_zuordnen(akteur, auftrag, meilenstein)
    dienst.auftrag_freigeben(akteur, auftrag)
    auftrag.refresh_from_db()
    dienst.auftrag_uebernehmen(dienst.Akteur.aus_bindung(bindung), auftrag, auftrag.revision_nr)

    daten = _ergebnis(client, bindung, auftrag)["tests"]

    # Auch das andere Modul und das Pfadmuster ohne passende Datei.
    assert _kennungen(daten) == [tests[n].kennung for n in ("kern", "rand", "alles", "muster")]
    assert all("Erste Fassung" in e["faellig_grund"] for e in daten["liste"])


# --- Testergebnis: bei „fehlgeschlagen“ Fred ein Issue vorschlagen ---------------------------------


def _lauf_melden(client, bindung, ausgang) -> dict:
    s = bindung.klartext
    lauf = _gut(client, s, "kipm_test_beginnen", test="T-1", fred_sagte=None)["lauf"]
    daten = _gut(
        client,
        s,
        "kipm_test_ergebnis",
        test="T-1",
        lauf=lauf,
        ausgang=ausgang,
        fred_sagte=None,
        **LAUF,
    )
    assert daten["lauf"] == lauf
    return daten


def test_fehlgeschlagenes_testergebnis_fordert_zum_issue_auf(client, akteur, projekt, bindung):
    _test(akteur, projekt, "Durchgang Rechnung")
    auftraege = Auftrag.objects.count()

    daten = _lauf_melden(client, bindung, "fehlgeschlagen")

    assert daten["test"]["zustand"] == "fehlgeschlagen"
    hinweis = daten["hinweis"]
    for wort in ("T-1", f"Lauf {daten['lauf']}", "abc1234", "Fred", "Issue", "Ja"):
        assert wort in hinweis, wort
    assert "kipm_auftrag_anlegen" in hinweis and "art=issue" in hinweis
    # KI-PM legt selbst keines an.
    assert Auftrag.objects.count() == auftraege
    assert hinweis == tests_liste.hinweis_nach_lauf(
        Test.objects.get(), Test.objects.get().laeufe.get()
    )


def test_bestandenes_testergebnis_hat_keinen_hinweis(client, akteur, projekt, bindung):
    _test(akteur, projekt, "Durchgang Rechnung")
    daten = _lauf_melden(client, bindung, "bestanden")
    assert daten["test"]["zustand"] == "bestanden" and daten["hinweis"] is None


@pytest.mark.parametrize("ausgang", ["bestanden", "fehlgeschlagen"])
def test_testergebnis_sagt_wenn_der_test_wieder_faellig_ist(
    client, akteur, projekt, bindung, ausgang
):
    """Kam während des Laufs eine Änderung, gilt das Ergebnis nicht für den neuen Stand."""
    t = _test(akteur, projekt, "Durchgang Rechnung")
    s = bindung.klartext
    lauf = _gut(client, s, "kipm_test_beginnen", test="T-1", fred_sagte=None)["lauf"]
    tests_liste.aendern(akteur, t, erwartete_revision=1, ausfuehrung="uv run pytest neu")

    daten = _gut(
        client,
        s,
        "kipm_test_ergebnis",
        test="T-1",
        lauf=lauf,
        ausgang=ausgang,
        fred_sagte=None,
        **LAUF,
    )

    assert daten["test"]["zustand"] == "faellig"
    assert "wieder fällig" in daten["hinweis"] and f"Lauf {lauf}" in daten["hinweis"]
    assert ("Issue" in daten["hinweis"]) is (ausgang == "fehlgeschlagen")


# --- Grenzen ---------------------------------------------------------------------------------------


def test_hinweise_zeigen_nie_ein_fremdes_projekt_oder_einen_schluessel(
    client, akteur, projekt, projekt_b, bindung_b
):
    token = "ghp_" + "a" * 30
    _test(akteur, projekt, "fremder-test-geheim")
    _test(akteur, projekt_b, f"Eigener {token}", ausfuehrung=f"make test {token}")

    daten = _gut(client, bindung_b.klartext, "kipm_auftrag_anlegen", titel="N", text="b")

    text = str(daten)
    assert "fremder-test-geheim" not in text and token not in text
    assert _kennungen(daten["tests"]) == ["T-1"] and daten["tests"]["vorhanden"] == 1
    # Beim Ergebnis steht auch die Ausführung in der Antwort: ebenfalls ohne Schlüssel.
    auftrag = _in_arbeit(akteur, projekt_b, bindung_b)
    fertig = _ergebnis(client, bindung_b, auftrag)
    assert _kennungen(fertig["tests"]) == ["T-1"]
    assert "make test" in fertig["tests"]["liste"][0]["ausfuehrung"]
    assert "fremder-test-geheim" not in str(fertig) and token not in str(fertig)


def test_lange_liste_wird_gekuerzt_und_gezaehlt(client, akteur, projekt, bindung):
    for i in range(tests_liste.ERINNERN_HOECHSTENS + 2):
        _test(akteur, projekt, f"Test {i}")
    daten = _gut(client, bindung.klartext, "kipm_auftrag_anlegen", titel="Neu", text="b")["tests"]
    assert len(daten["liste"]) == tests_liste.ERINNERN_HOECHSTENS and daten["weitere"] == 2
    assert daten["vorhanden"] == tests_liste.ERINNERN_HOECHSTENS + 2
