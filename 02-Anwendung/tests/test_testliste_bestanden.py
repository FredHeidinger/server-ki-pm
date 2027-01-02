"""KIPM-66: Der Sitzungsstart nennt die bestandenen Tests mit dem Stand ihres letzten Laufs.

Der Start-Hook ``kipm_start.py`` (ClaudeMasterSetup, CMS-15) vergleicht diesen Stand mit den Commits
im Ordner und fordert zu ``kipm_test_aenderung`` auf, wenn danach Code eines Tests geändert wurde.
Ein eigener Abruf von ``api/tests/`` würde bei jedem Start die Bindung beschreiben; darum liefert
der Sitzungsstart ``tests.bestanden`` mit (Kennung, Stand, Pfadmuster), additiv und ohne zu
schreiben. Die Regel steht in ``steuerung/tests_liste.py`` (``bestanden_fuer_sitzungsstart``).
"""

import datetime

import pytest
from django.apps import apps
from django.core import serializers
from django.test import Client
from django.utils import timezone

from steuerung import api, dienst, tests_liste
from steuerung.models import Ereignis, Test, Testlauf
from tests.conftest import am_pc

pytestmark = pytest.mark.django_db

PFAD = "/api/sitzungsstart/"


def _start(schluessel, **kopfzeilen) -> dict:
    antwort = Client(headers={"Authorization": f"Bearer {schluessel}", **kopfzeilen}).get(PFAD)
    assert antwort.status_code == 200, antwort.content
    return antwort.json()


@pytest.fixture
def pc_zugang(akteur):
    b, schluessel = dienst.bindung_anlegen(akteur, None, name="Claude Code auf Freds PC")
    b.klartext = schluessel
    return b


def _test(akteur, projekt, name, **gehoert_zu) -> Test:
    return tests_liste.anlegen(
        akteur, projekt, name=name, ausfuehrung="uv run pytest", **am_pc(gehoert_zu)
    )


def _gelaufen(akteur, test, ausgang="bestanden", stand="abc1234") -> Testlauf:
    lauf = tests_liste.lauf_beginnen(akteur, test)
    return tests_liste.lauf_ergebnis(
        akteur, test, lauf=lauf, ausgang=ausgang, befehl="uv run pytest", stand=stand
    )


def test_bestanden_nennt_kennung_stand_und_pfadmuster(akteur, projekt, bindung):
    gruen = _test(akteur, projekt, "Durchgang", pfadmuster=["src/**", "lib/rechnung.py"])
    _gelaufen(akteur, gruen)
    zweimal = _test(akteur, projekt, "Zweimal gelaufen")
    _gelaufen(akteur, zweimal, stand="aaa1111")
    _gelaufen(akteur, zweimal, stand="bbb2222")  # es zählt der letzte Lauf
    _test(akteur, projekt, "Fällig, nie gelaufen")
    rot = _test(akteur, projekt, "Fehlgeschlagen")
    _gelaufen(akteur, rot, "fehlgeschlagen")
    wieder = _test(akteur, projekt, "Bestanden, dann fällig")
    _gelaufen(akteur, wieder)
    tests_liste.aenderung_melden(akteur, projekt, dateien=["src/x.py"], stand="ccc3333")
    laeuft = _test(akteur, projekt, "Läuft gerade", pfadmuster=["doc/**"])
    _gelaufen(akteur, laeuft)
    tests_liste.lauf_beginnen(akteur, laeuft)
    still = _test(akteur, projekt, "Läuft ohne Ergebnis", pfadmuster=["doc/**"])
    _gelaufen(akteur, still)
    alt = tests_liste.lauf_beginnen(akteur, still)
    Testlauf.objects.filter(pk=alt.pk).update(
        begonnen_am=timezone.now() - datetime.timedelta(hours=dienst.STILL_STUNDEN + 1)
    )
    weg = _test(akteur, projekt, "Nicht mehr gebraucht", pfadmuster=["doc/**"])
    _gelaufen(akteur, weg)
    weg.refresh_from_db()
    tests_liste.nicht_mehr_gebraucht(akteur, weg, erwartete_revision=weg.revision, grund="entfällt")
    ohne_lauf = _test(akteur, projekt, "Bestanden ohne Lauf", pfadmuster=["doc/**"])
    Test.objects.filter(pk=ohne_lauf.pk).update(
        zustand=Test.BESTANDEN, faellig_seit=None, faellig_grund=""
    )

    tests = _start(bindung.klartext)["tests"]

    # Die gemeldete Änderung an src/x.py machte „Durchgang“ (src/**) und die Tests ohne Pfadmuster
    # fällig; die übrigen laufen, sind außer Betrieb oder haben keinen Lauf: nichts ist bestanden.
    assert tests["bestanden"] == []
    for t in (gruen, zweimal, wieder):
        t.refresh_from_db()
        assert t.zustand == Test.FAELLIG
    _gelaufen(akteur, zweimal, stand="ddd4444")
    _gelaufen(akteur, wieder, stand="ddd4444")
    _gelaufen(akteur, gruen)

    tests = _start(bindung.klartext)["tests"]

    assert tests["bestanden"] == [
        {"kennung": gruen.kennung, "stand": "abc1234", "pfadmuster": ["src/**", "lib/rechnung.py"]},
        {"kennung": zweimal.kennung, "stand": "ddd4444", "pfadmuster": []},
        {"kennung": wieder.kennung, "stand": "ddd4444", "pfadmuster": []},
    ]
    # Die übrigen Felder bleiben, wie sie waren; der Vertrag wird nicht erhöht.
    assert {"vorhanden", "hinweis", "liste", "weitere", "ausgeblendet"} < set(tests)
    assert api.SITZUNGSSTART_VERTRAG == 1


def test_bestanden_nur_fuer_den_arbeitsort_der_sitzung(akteur, projekt, bindung, pc_zugang):
    dienst.arbeitsort_anlegen(akteur, projekt, kennung="ort-a", name="Ordner A", pfad=r"C:\Synth\A")
    dienst.arbeitsort_anlegen(akteur, projekt, kennung="ort-b", name="Ordner B", pfad=r"C:\Synth\B")
    ohne = _test(akteur, projekt, "Ohne Arbeitsort")
    nur_a = _test(akteur, projekt, "Nur A", arbeitsorte=["ort-a"])
    nur_b = _test(akteur, projekt, "Nur B", arbeitsorte=["ort-b"])
    beide = _test(akteur, projekt, "A und B", arbeitsorte=["ort-a", "ort-b"])
    im_modul = _test(akteur, projekt, "Im Modul", module=["kern"])  # ein Modul filtert nicht
    for t in (ohne, nur_a, nur_b, beide, im_modul):
        _gelaufen(akteur, t)

    def kennungen(daten):
        return [e["kennung"] for e in daten["tests"]["bestanden"]]

    in_a = _start(pc_zugang.klartext, **{"X-KIPM-Ordner": r"C:\Synth\A\src"})
    assert in_a["projekt"] == projekt.kennung
    assert kennungen(in_a) == [ohne.kennung, nur_a.kennung, beide.kennung, im_modul.kennung]
    in_b = _start(bindung.klartext, **{"X-KIPM-Ordner": r"C:\Synth\B"})
    assert kennungen(in_b) == [ohne.kennung, nur_b.kennung, beide.kennung, im_modul.kennung]
    # Ohne bekannten Arbeitsort nur die Tests, die keinem Arbeitsort zugeordnet sind.
    ohne_ort = _start(pc_zugang.klartext, **{"X-KIPM-Projekt": projekt.kennung})
    assert kennungen(ohne_ort) == [ohne.kennung, im_modul.kennung]
    assert kennungen(_start(bindung.klartext)) == [ohne.kennung, im_modul.kennung]


def test_bestanden_hoechstens_fuenfzig_nach_nummer(akteur, projekt, bindung):
    tests = [_test(akteur, projekt, f"Test {i}") for i in range(53)]
    for t in reversed(tests):
        _gelaufen(akteur, t)

    bestanden = _start(bindung.klartext)["tests"]["bestanden"]

    assert tests_liste.BESTANDEN_HOECHSTENS == 50
    assert [e["kennung"] for e in bestanden] == [t.kennung for t in tests[:50]]


def test_bestanden_leer_ohne_testliste_und_null_ohne_projekt(akteur, projekt, bindung, pc_zugang):
    assert _start(bindung.klartext)["tests"]["bestanden"] == []
    _gelaufen(akteur, _test(akteur, projekt, "Durchgang"))
    fremd = _start(pc_zugang.klartext, **{"X-KIPM-Ordner": r"W:\Fremd"})
    assert fremd["projekt"] is None and fremd["tests"] is None


def test_bestanden_schreibt_nichts(akteur, projekt, bindung, pc_zugang):
    dienst.arbeitsort_anlegen(akteur, projekt, kennung="ort-a", name="Ordner A", pfad=r"C:\Synth\A")
    _gelaufen(akteur, _test(akteur, projekt, "Durchgang", arbeitsorte=["ort-a"]))

    def abbild():
        return {
            m._meta.label: serializers.serialize("json", m.objects.all())
            for m in apps.get_app_config("steuerung").get_models()
        }

    vorher, ereignisse = abbild(), Ereignis.objects.count()
    d = _start(pc_zugang.klartext, **{"X-KIPM-Ordner": r"C:\Synth\A"})
    assert len(d["tests"]["bestanden"]) == 1
    assert abbild() == vorher and Ereignis.objects.count() == ereignisse


def test_bestanden_fremdes_projekt_und_schluessel_erscheinen_nie(
    akteur, projekt, projekt_b, bindung
):
    token = "ghp_" + "b" * 30
    _gelaufen(akteur, _test(akteur, projekt_b, "fremder-test", pfadmuster=["fremd-geheim/**"]))
    eigen = _test(akteur, projekt, "Durchgang", pfadmuster=[f"src/{token}/**"])
    _gelaufen(akteur, eigen, stand=f"abc1234 {token}")

    antwort = Client(headers={"Authorization": f"Bearer {bindung.klartext}"}).get(PFAD)

    text = antwort.content.decode()
    assert "fremd-geheim" not in text and token not in text
    assert [e["kennung"] for e in antwort.json()["tests"]["bestanden"]] == [eigen.kennung]


def test_auftragsliste_traegt_kein_bestanden(akteur, projekt):
    _gelaufen(akteur, _test(akteur, projekt, "Durchgang"))
    assert "bestanden" not in tests_liste.fuer_auftragsliste(projekt)
    assert "bestanden" not in tests_liste.fuer_sitzungsstart(projekt)
