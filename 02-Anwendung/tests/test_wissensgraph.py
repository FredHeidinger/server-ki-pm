"""Wissensgraph (Server-KI-PM, Freds Ja vom 03.12.2026): Entscheidungen und Texte tragen Kanten
„gilt für“, „ersetzt“ und „präzisiert“; ``kipm_was_gilt`` liefert je Arbeitsort und Pfad nur das
gültige Wissen, Fred sieht dieselbe Liste im Wissen."""

import pytest
from django.urls import reverse

from steuerung import akte, dienst, wissensgraph
from steuerung.models import Ereignis, WerkbankProjektbindung, Wissenskante
from tests.test_mcp import _werkzeug

pytestmark = pytest.mark.django_db


@pytest.fixture
def pc_zugang(akteur):
    b, schluessel = dienst.bindung_anlegen(akteur, None, name="Claude Code auf Freds PC")
    b.klartext = schluessel
    return b


@pytest.fixture
def ort(akteur, projekt):
    return projekt.arbeitsorte.get(kennung="repo")


@pytest.fixture
def kernort(akteur, projekt):
    return dienst.arbeitsort_anlegen(
        akteur, projekt, kennung="kern-repo", name="Kern-Repo", modul=projekt.module.get()
    )


def _e(akteur, projekt, text, warum=""):
    return akte.entscheidung_eintragen(akteur, projekt, entscheidung=text, warum=warum)


def _kennungen(ergebnis) -> list[str]:
    return [e["kennung"] for e in ergebnis["eintraege"]]


# --- Kanten setzen und auswerten ------------------------------------------------------------


def test_stammdateien_regel_gilt_nur_fuer_dateien_im_repo_stamm(akteur, projekt, ort):
    e = _e(akteur, projekt, "Dateien im Repo-Stamm schreibt die Werkbank nie.", "Käfiggrenze")
    k = wissensgraph.kante_setzen(
        akteur,
        projekt,
        quelle=e.nummer,
        art="gilt_fuer",
        arbeitsort=ort,
        pfad="/",
        anlass="zuschnitt",
        regel="Keine Datei im Repo-Stamm in den Schreibumfang.",
    )
    assert k.art == Wissenskante.GILT_FUER
    stamm = wissensgraph.was_gilt(akteur, projekt, arbeitsort=ort, pfade=["PLAYBOOK.md"])
    assert _kennungen(stamm) == [e.nummer]
    eintrag = stamm["eintraege"][0]
    assert eintrag["regel"] == "Keine Datei im Repo-Stamm in den Schreibumfang."
    assert eintrag["warum"] == "Käfiggrenze"
    assert "Repo-Stamm" in eintrag["gilt_fuer"][0]
    unterordner = wissensgraph.was_gilt(akteur, projekt, arbeitsort=ort, pfade=["src/a.py"])
    assert _kennungen(unterordner) == []
    ohne_pfad = wissensgraph.was_gilt(akteur, projekt, arbeitsort=ort)
    assert _kennungen(ohne_pfad) == [e.nummer]


def test_ordner_und_datei_pfade(akteur, projekt, ort):
    e = _e(akteur, projekt, "Nachweise nur im eigenen Unterordner.")
    wissensgraph.kante_setzen(akteur, projekt, quelle=e.nummer, art="gilt_fuer", pfad="evidence/")
    assert _kennungen(wissensgraph.was_gilt(akteur, projekt, pfade=["evidence/x/b.md"])) == [
        e.nummer
    ]
    assert _kennungen(wissensgraph.was_gilt(akteur, projekt, pfade=["evidence/"])) == [e.nummer]
    assert _kennungen(wissensgraph.was_gilt(akteur, projekt, pfade=["evidenceplus/a"])) == []


def test_ersetzte_entscheidung_faellt_weg_und_kommt_nach_aufheben_zurueck(akteur, projekt):
    alt = _e(akteur, projekt, "Alte Regel")
    neu = _e(akteur, projekt, "Neue Regel")
    for e in (alt, neu):
        wissensgraph.kante_setzen(akteur, projekt, quelle=e.nummer, art="gilt_fuer")
    kante = wissensgraph.kante_setzen(
        akteur, projekt, quelle=neu.nummer, art="ersetzt", ziel=alt.nummer
    )
    ergebnis = wissensgraph.was_gilt(akteur, projekt)
    assert _kennungen(ergebnis) == [neu.nummer]
    assert ergebnis["eintraege"][0]["ersetzt"] == [alt.nummer]
    wissensgraph.kante_aufheben(akteur, projekt, kante.pk)
    assert sorted(_kennungen(wissensgraph.was_gilt(akteur, projekt))) == sorted(
        [alt.nummer, neu.nummer]
    )


def test_praezisierung_steht_an_beiden_eintraegen(akteur, projekt):
    grund = _e(akteur, projekt, "Grundregel")
    genauer = _e(akteur, projekt, "Genauer")
    for e in (grund, genauer):
        wissensgraph.kante_setzen(akteur, projekt, quelle=e.nummer, art="gilt_fuer")
    wissensgraph.kante_setzen(
        akteur, projekt, quelle=genauer.nummer, art="praezisiert", ziel=grund.nummer
    )
    eintraege = {e["kennung"]: e for e in wissensgraph.was_gilt(akteur, projekt)["eintraege"]}
    assert eintraege[genauer.nummer]["praezisiert"] == [grund.nummer]
    assert eintraege[grund.nummer]["praezisiert_durch"] == [genauer.nummer]


def test_modulkante_gilt_fuer_arbeitsorte_des_moduls(akteur, projekt, ort, kernort):
    e = _e(akteur, projekt, "Nur für Kern")
    wissensgraph.kante_setzen(
        akteur, projekt, quelle=e.nummer, art="gilt_fuer", modul=projekt.module.get()
    )
    assert _kennungen(wissensgraph.was_gilt(akteur, projekt, arbeitsort=kernort)) == [e.nummer]
    assert _kennungen(wissensgraph.was_gilt(akteur, projekt, arbeitsort=ort)) == []


def test_anlass_und_nur_werkbank(akteur, projekt, ort, w_pbindung):
    zuschnitt = _e(akteur, projekt, "Beim Schneiden")
    immer = _e(akteur, projekt, "Immer")
    werkbank = _e(akteur, projekt, "Nur Werkbank")
    wissensgraph.kante_setzen(
        akteur, projekt, quelle=zuschnitt.nummer, art="gilt_fuer", anlass="zuschnitt"
    )
    wissensgraph.kante_setzen(akteur, projekt, quelle=immer.nummer, art="gilt_fuer")
    wissensgraph.kante_setzen(
        akteur, projekt, quelle=werkbank.nummer, art="gilt_fuer", nur_werkbank=True
    )
    bearbeitung = wissensgraph.was_gilt(akteur, projekt, arbeitsort=ort, anlass="bearbeitung")
    assert sorted(_kennungen(bearbeitung)) == sorted([immer.nummer, werkbank.nummer])
    ohne_werkbank = dienst.arbeitsort_anlegen(akteur, projekt, kennung="frei", name="Frei")
    # Ein neuer Ort bekommt die Bindung der Werkbank, die das Projekt bedient; ohne sie arbeitet
    # dort keine Werkbank.
    WerkbankProjektbindung.objects.filter(arbeitsort=ohne_werkbank).delete()
    assert _kennungen(
        wissensgraph.was_gilt(akteur, projekt, arbeitsort=ohne_werkbank, anlass="bearbeitung")
    ) == [immer.nummer]


def test_text_als_quelle_mit_inhalt(akteur, projekt):
    u = akte.text_anlegen(akteur, projekt, titel="Auftragsregeln", text="1. Klein schneiden.")
    wissensgraph.kante_setzen(
        akteur, projekt, quelle=u.kennung, art="gilt_fuer", anlass="zuschnitt"
    )
    ergebnis = wissensgraph.was_gilt(akteur, projekt, anlass="zuschnitt")
    assert ergebnis["eintraege"][0]["kennung"] == u.kennung
    assert ergebnis["eintraege"][0]["inhalt"] == "1. Klein schneiden."
    akte.unterlage_archivieren(akteur, u, True)
    assert wissensgraph.was_gilt(akteur, projekt)["eintraege"] == []


def test_zurueckgezogene_und_vorgeschlagene_gelten_nicht(akteur, projekt):
    e = _e(akteur, projekt, "Gilt nicht mehr")
    wissensgraph.kante_setzen(akteur, projekt, quelle=e.nummer, art="gilt_fuer")
    akte.entscheidung_aendern(akteur, projekt, e, erwarteter_stand=1, zurueckziehen=True)
    frage = akte.entscheidung_fragen(
        dienst.Akteur.aus_benutzer(akteur.benutzer), projekt, frage="Offen?"
    )
    wissensgraph.kante_setzen(akteur, projekt, quelle=frage.nummer, art="gilt_fuer")
    assert wissensgraph.was_gilt(akteur, projekt)["eintraege"] == []


def test_ohne_einordnung_wird_gezaehlt(akteur, projekt):
    eingeordnet = _e(akteur, projekt, "Eingeordnet")
    _e(akteur, projekt, "Lose eins")
    _e(akteur, projekt, "Lose zwei")
    akte.text_anlegen(akteur, projekt, titel="Notiz", text="lose")
    wissensgraph.kante_setzen(akteur, projekt, quelle=eingeordnet.nummer, art="gilt_fuer")
    ohne = wissensgraph.was_gilt(akteur, projekt)["ohne_einordnung"]
    assert ohne == {"entscheidungen": 2, "texte": 1}


# --- Prüfungen beim Setzen ------------------------------------------------------------------


@pytest.mark.parametrize("pfad", ["/abs/pfad", "../raus", "C:/x", "a/../b"])
def test_ungueltige_pfade_abgewiesen(akteur, projekt, pfad):
    e = _e(akteur, projekt, "Regel")
    with pytest.raises(dienst.DienstFehler):
        wissensgraph.kante_setzen(akteur, projekt, quelle=e.nummer, art="gilt_fuer", pfad=pfad)


def test_ersetzen_ohne_kreis_und_nicht_sich_selbst(akteur, projekt):
    a, b = _e(akteur, projekt, "A"), _e(akteur, projekt, "B")
    with pytest.raises(dienst.DienstFehler):
        wissensgraph.kante_setzen(akteur, projekt, quelle=a.nummer, art="ersetzt", ziel=a.nummer)
    wissensgraph.kante_setzen(akteur, projekt, quelle=a.nummer, art="ersetzt", ziel=b.nummer)
    with pytest.raises(dienst.Konflikt):
        wissensgraph.kante_setzen(akteur, projekt, quelle=b.nummer, art="ersetzt", ziel=a.nummer)
    with pytest.raises(dienst.DienstFehler):
        wissensgraph.kante_setzen(akteur, projekt, quelle=a.nummer, art="ersetzt")


def test_gleiche_kante_nur_einmal(akteur, projekt):
    e = _e(akteur, projekt, "Einmal")
    wissensgraph.kante_setzen(akteur, projekt, quelle=e.nummer, art="gilt_fuer", pfad="src/")
    with pytest.raises(dienst.Konflikt):
        wissensgraph.kante_setzen(akteur, projekt, quelle=e.nummer, art="gilt_fuer", pfad="src/")


def test_fremdes_wissen_und_fremde_orte_nicht_gefunden(akteur, projekt, projekt_b):
    fremd = _e(akteur, projekt_b, "Fremd")
    eigen = _e(akteur, projekt, "Eigen")
    with pytest.raises(dienst.KeinZugriff):
        wissensgraph.kante_setzen(akteur, projekt, quelle=fremd.nummer, art="gilt_fuer")
    with pytest.raises(dienst.KeinZugriff):
        wissensgraph.kante_setzen(
            akteur,
            projekt,
            quelle=eigen.nummer,
            art="gilt_fuer",
            arbeitsort=projekt_b.arbeitsorte.first(),
        )
    with pytest.raises(dienst.KeinZugriff):
        wissensgraph.kante_setzen(
            akteur, projekt, quelle=eigen.nummer, art="ersetzt", ziel=fremd.nummer
        )


def test_setzen_und_aufheben_stehen_im_verlauf(akteur, projekt):
    e = _e(akteur, projekt, "Im Verlauf")
    vorher = Ereignis.objects.count()
    k = wissensgraph.kante_setzen(akteur, projekt, quelle=e.nummer, art="gilt_fuer", pfad="src/")
    wissensgraph.kante_aufheben(akteur, projekt, k.pk)
    neu = list(Ereignis.objects.order_by("id")[vorher:])
    assert [x.ereignis for x in neu] == ["Wissenskante gesetzt", "Wissenskante aufgehoben"]
    assert all(x.objekt_kennung == e.nummer for x in neu)
    k.refresh_from_db()
    assert k.aufgehoben_am is not None
    with pytest.raises(dienst.Konflikt):
        wissensgraph.kante_aufheben(akteur, projekt, k.pk)


# --- Schnittstelle --------------------------------------------------------------------------


def test_mcp_setzen_lesen_aufheben(client, akteur, projekt, ort, pc_zugang):
    e = _e(akteur, projekt, "Über MCP")
    fehler, daten = _werkzeug(
        client,
        pc_zugang.klartext,
        "kipm_wissenskante_setzen",
        projekt=projekt.kennung,
        quelle=e.nummer,
        art="gilt_fuer",
        arbeitsort=ort.kennung,
        pfad="/",
        anlass="zuschnitt",
        regel="Nie im Stamm",
    )
    assert not fehler, daten
    kante = daten["kante"]
    assert kante["quelle"] == e.nummer and kante["pfad"] == "/"
    fehler, daten = _werkzeug(
        client,
        pc_zugang.klartext,
        "kipm_was_gilt",
        projekt=projekt.kennung,
        arbeitsort=ort.kennung,
        pfade=["PLAYBOOK.md"],
        anlass="zuschnitt",
        fred_sagte=None,
    )
    assert not fehler, daten
    assert _kennungen(daten) == [e.nummer]
    fehler, daten = _werkzeug(
        client,
        pc_zugang.klartext,
        "kipm_wissenskante_aufheben",
        projekt=projekt.kennung,
        kante=kante["id"],
    )
    assert not fehler, daten
    fehler, daten = _werkzeug(
        client, pc_zugang.klartext, "kipm_was_gilt", projekt=projekt.kennung, fred_sagte=None
    )
    assert not fehler and daten["eintraege"] == []


def test_mcp_setzen_ohne_fred_sagte_abgewiesen(client, akteur, projekt, pc_zugang):
    e = _e(akteur, projekt, "Ohne Worte")
    fehler, _ = _werkzeug(
        client,
        pc_zugang.klartext,
        "kipm_wissenskante_setzen",
        projekt=projekt.kennung,
        quelle=e.nummer,
        art="gilt_fuer",
        fred_sagte=None,
    )
    assert fehler
    assert not Wissenskante.objects.exists()


def test_projektschluessel_sieht_kein_fremdes_wissen(client, akteur, projekt, projekt_b, bindung):
    fremd = _e(akteur, projekt_b, "Fremd")
    wissensgraph.kante_setzen(akteur, projekt_b, quelle=fremd.nummer, art="gilt_fuer")
    fehler, daten = _werkzeug(client, bindung.klartext, "kipm_was_gilt", fred_sagte=None)
    assert not fehler and daten["eintraege"] == []


# --- Oberfläche -----------------------------------------------------------------------------


def test_wissen_zeigt_kanten_und_was_gilt_hier(owner_client, akteur, projekt, ort):
    alt = _e(akteur, projekt, "Alte Regel")
    neu = _e(akteur, projekt, "Neue Regel für den Stamm")
    wissensgraph.kante_setzen(
        akteur,
        projekt,
        quelle=neu.nummer,
        art="gilt_fuer",
        arbeitsort=ort,
        pfad="/",
        anlass="zuschnitt",
    )
    wissensgraph.kante_setzen(akteur, projekt, quelle=neu.nummer, art="ersetzt", ziel=alt.nummer)
    seite = owner_client.get(reverse("akte_wissen", args=[projekt.kennung])).content.decode()
    assert "Was gilt hier" in seite
    assert f"ersetzt {alt.nummer}" in seite and f"ersetzt durch {neu.nummer}" in seite
    adresse = reverse("wissen_was_gilt", args=[projekt.kennung, ort.kennung])
    assert adresse in seite
    gilt = owner_client.get(adresse).content.decode()
    assert "Neue Regel für den Stamm" in gilt and "Alte Regel" not in gilt
    assert "Repo-Stamm" in gilt
    assert (
        owner_client.get(
            reverse("wissen_was_gilt", args=[projekt.kennung, "gibts-nicht"])
        ).status_code
        == 404
    )
