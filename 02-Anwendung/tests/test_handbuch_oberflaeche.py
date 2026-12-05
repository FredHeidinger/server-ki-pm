"""Handbuch in der Oberfläche: Fred sieht, was gilt (Kapitel mit Fassung), bestätigt eine
vorgeschlagene Kapiteländerung mit einem Klick oder lehnt sie ab, und sieht am Auftrag, ob sich
dessen Grundlage geändert hat."""

import pytest
from django.urls import reverse

from steuerung import akte, handbuch
from steuerung.models import Entscheidung, Unterlage
from tests.conftest import arbeitspaket

pytestmark = pytest.mark.django_db

BETRIEB = "Betrieb: läuft auf dem Server.\nDaten: Altdaten werden übernommen."


@pytest.fixture
def kapitel(akteur, projekt):
    return akte.text_anlegen(
        akteur, projekt, titel="Betrieb und Daten", text=BETRIEB, handbuch="kapitel"
    )


def _wissen(client, projekt) -> str:
    return client.get(reverse("akte_wissen", kwargs={"kennung": projekt.kennung})).content.decode()


def test_wissen_zeigt_handbuch_mit_fassung_und_groesse(owner_client, akteur, projekt, kapitel):
    akte.text_anlegen(akteur, projekt, titel="Grundsätze", text="Zweck: x", handbuch="grundsatz")
    akte.text_anlegen(akteur, projekt, titel="Alte Notiz", text="nur Quelle")
    html = _wissen(owner_client, projekt)
    kopf, rest = html.split('id="texte"', 1)
    assert 'id="handbuch"' in kopf
    assert "Betrieb und Daten" in kopf and "Grundsätze" in kopf
    assert "Fassung 1" in kopf and f"{len(BETRIEB)} von {handbuch.KAPITEL_GRENZE} Zeichen" in kopf
    # Teile des Handbuchs stehen nur dort, gewöhnliche Texte nur unter „Texte“.
    assert "Alte Notiz" in rest and "Alte Notiz" not in kopf
    assert "Betrieb und Daten" not in rest


def test_wissen_ohne_handbuch_erklaert_den_weg(owner_client, akteur, projekt):
    akte.text_anlegen(akteur, projekt, titel="Alte Notiz", text="nur Quelle")
    html = _wissen(owner_client, projekt)
    assert 'id="handbuch"' in html and "Noch kein Handbuch" in html


def test_eingearbeitete_entscheidung_steht_nur_noch_als_verlauf(
    owner_client, akteur, projekt, kapitel
):
    akte.entscheidung_eintragen(
        akteur,
        projekt,
        entscheidung="Keine Altdaten übernehmen",
        warum="Neuaufbau",
        kapitel=kapitel,
        alt="Altdaten werden übernommen.",
        neu="Es werden keine Altdaten übernommen.",
    )
    akte.entscheidung_eintragen(akteur, projekt, entscheidung="Noch offen im Handbuch")
    html = _wissen(owner_client, projekt)
    gilt, verlauf = html.split('id="eingearbeitet"', 1)
    assert "Noch offen im Handbuch" in gilt and "Keine Altdaten übernehmen" not in gilt
    assert "Keine Altdaten übernehmen" in verlauf and "Fassung 2" in verlauf


def test_neuer_text_als_kapitel_von_hand(owner_client, projekt):
    adresse = reverse("unterlage_neu", kwargs={"kennung": projekt.kennung})
    assert 'name="handbuch"' in owner_client.get(adresse).content.decode()
    antwort = owner_client.post(
        adresse, {"art": "text", "titel": "Zugänge", "text": "Wer darf was.", "handbuch": "kapitel"}
    )
    assert antwort.status_code == 302
    assert projekt.unterlagen.get(titel="Zugänge").handbuch == Unterlage.KAPITEL


def test_text_ins_handbuch_aufnehmen_und_grenze(owner_client, akteur, projekt):
    u = akte.text_anlegen(akteur, projekt, titel="Lang", text="x" * (handbuch.KAPITEL_GRENZE + 1))
    kurz = akte.text_anlegen(akteur, projekt, titel="Kurz", text="passt")

    def setzen(text, art):
        return owner_client.post(
            reverse(
                "unterlage_aktion",
                kwargs={"kennung": projekt.kennung, "nummer": text.nummer, "aktion": "handbuch"},
            ),
            {"handbuch": art},
            follow=True,
        ).content.decode()

    assert "zu lang" in setzen(u, "kapitel")
    u.refresh_from_db()
    assert u.handbuch == ""
    html = setzen(kurz, "kapitel")
    kurz.refresh_from_db()
    assert kurz.handbuch == Unterlage.KAPITEL
    assert f"5 von {handbuch.KAPITEL_GRENZE} Zeichen" in html and "Kapitel" in html


def test_vorschlag_zeigt_bisher_und_neu_und_ja_arbeitet_ein(owner_client, akteur, projekt, kapitel):
    e = akte.entscheidung_fragen(
        akteur,
        projekt,
        frage="Sollen Altdaten wegfallen?",
        kapitel=kapitel,
        alt="Altdaten werden übernommen.",
        neu="Es werden keine Altdaten übernommen.",
    )
    html = owner_client.get(
        reverse("projekt_detail", kwargs={"kennung": projekt.kennung})
    ).content.decode()
    assert "Betrieb und Daten" in html
    assert "Bisher" in html and "Altdaten werden übernommen." in html
    assert "Neu" in html and "Es werden keine Altdaten übernommen." in html
    assert "Ja, so ändern" in html and "Ablehnen" in html
    owner_client.post(
        reverse("entscheidung_antworten", kwargs={"kennung": projekt.kennung, "nummer": e.pk}),
        {"stand": e.stand, "antwort": ""},
    )
    kapitel.refresh_from_db()
    assert kapitel.aktuelle_nr == 2
    assert "keine Altdaten" in akte.aktuelle_fassung(kapitel).text


def test_ablehnen_laesst_das_kapitel(owner_client, akteur, projekt, kapitel):
    e = akte.entscheidung_fragen(
        akteur, projekt, frage="Server wechseln?", kapitel=kapitel, neu="Umzug auf neuen Server."
    )
    owner_client.post(
        reverse("entscheidung_antworten", kwargs={"kennung": projekt.kennung, "nummer": e.pk}),
        {"stand": e.stand, "ablehnen": "1"},
    )
    e.refresh_from_db()
    kapitel.refresh_from_db()
    assert e.zustand == Entscheidung.ZURUECKGEZOGEN and kapitel.aktuelle_nr == 1


def test_auftragsseite_nennt_kapitel_und_geaenderte_grundlage(
    owner_client, akteur, projekt, kapitel
):
    a = arbeitspaket(akteur, projekt)
    adresse = reverse("auftrag_detail", kwargs={"auftrag_id": a.pk})
    # Zuordnen von Hand, ohne JavaScript: Häkchen und Speichern.
    antwort = owner_client.post(
        reverse("auftrag_kapitel", kwargs={"auftrag_id": a.pk}), {"kapitel": [kapitel.pk]}
    )
    assert antwort.status_code == 302
    html = owner_client.get(adresse).content.decode()
    assert "Betrieb und Daten" in html and "Fassung 1" in html
    assert "Grundlage geändert" not in html
    akte.text_neue_version(
        akteur, kapitel, text=BETRIEB + "\nNeu: Sicherung täglich.", erwartete_nr=1
    )
    html = owner_client.get(adresse).content.decode()
    assert "Grundlage geändert" in html and "geplant auf Fassung 1" in html
    # Auch das Wissen nennt die betroffenen Aufträge.
    assert a.nummer in _wissen(owner_client, projekt).split('id="texte"', 1)[0]


def test_text_eines_kapitels_ist_lesbar_gefaerbt():
    """Die Textansicht steht auf heller Fläche; ohne eigene Farbe erbte sie Weiß von ``pre``."""
    from pathlib import Path

    stil = Path(__file__).resolve().parents[1] / "steuerung/static/steuerung/stil.css"
    regel = next(
        z for z in stil.read_text(encoding="utf-8").splitlines() if z.startswith(".textansicht")
    )
    assert "background: var(--hell)" in regel and "color: var(--blau)" in regel


def test_kapitelseite_nennt_auftraege_und_entscheidungen(owner_client, akteur, projekt, kapitel):
    a = arbeitspaket(akteur, projekt)
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    akte.entscheidung_eintragen(
        akteur,
        projekt,
        entscheidung="Sicherung täglich",
        kapitel=kapitel,
        neu="Sicherung: täglich.",
    )
    html = owner_client.get(
        reverse("unterlage_detail", kwargs={"kennung": projekt.kennung, "nummer": kapitel.nummer})
    ).content.decode()
    assert "Handbuch: Kapitel" in html and "Fassung 2" in html
    assert a.nummer in html and "Grundlage geändert" in html and "geplant auf Fassung 1" in html
    assert "Sicherung täglich" in html and "Entscheidungen in diesem Kapitel" in html


# --- Befunde der Gegenprüfung -------------------------------------------------------------------


def test_eingearbeitete_entscheidung_zeigt_warum_zurueckziehen_nicht_geht(
    owner_client, akteur, projekt, kapitel
):
    e = akte.entscheidung_eintragen(
        akteur, projekt, entscheidung="Kein Server.", kapitel=kapitel, neu="Kein Serverbetrieb."
    )
    pfad = reverse("wissen_entscheidung", kwargs={"kennung": projekt.kennung, "nummer": e.pk})
    html = owner_client.get(pfad).content.decode()
    assert "Zurückziehen geht hier nicht" in html and kapitel.kennung in html
    assert 'name="zurueckziehen"' not in html and "disabled" in html
    # Auch am Formular vorbei bleibt sie stehen; Fred liest den Grund.
    antwort = owner_client.post(pfad, {"zurueckziehen": "1", "stand": e.stand}, follow=True)
    e.refresh_from_db()
    assert e.zustand == Entscheidung.ENTSCHIEDEN
    assert "neue Entscheidung" in antwort.content.decode()


def test_entscheidung_eines_anderen_projekts_bleibt_in_der_liste(
    owner_client, akteur, projekt, projekt_b, kapitel
):
    """Bestand: In einem Projekt eingearbeitet, im anderen weiter als Entscheidung zu lesen."""
    e = akte.entscheidung_eintragen(akteur, projekt, entscheidung="Gilt in beiden Projekten.")
    e.betroffene_projekte.add(projekt_b)
    Entscheidung.objects.filter(pk=e.pk).update(kapitel=kapitel, eingearbeitet_fassung=1)
    akte.text_anlegen(akteur, projekt_b, titel="Betrieb B", text="B läuft.", handbuch="kapitel")
    fremd = _wissen(owner_client, projekt_b)
    oben, _, verlauf = fremd.partition('id="eingearbeitet"')
    assert "Gilt in beiden Projekten." in oben and "Gilt in beiden Projekten." not in verlauf
    eigen = _wissen(owner_client, projekt)
    oben, _, verlauf = eigen.partition('id="eingearbeitet"')
    assert "Gilt in beiden Projekten." in verlauf


def test_auftrag_der_werkbank_verspricht_keine_zustellung(owner_client, akteur, projekt, kapitel):
    """Nur ein Chat bekommt Kapitel mit seiner Meldung."""
    from steuerung.models import Auftrag, Auftragskapitel

    a = arbeitspaket(akteur, projekt)
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    Auftrag.objects.filter(pk=a.pk).update(
        zustand=Auftrag.IN_ARBEIT,
        ausfuehrungsweg=Auftrag.WEG_WERKBANK,
        bearbeiter_benutzer=akteur.benutzer,
    )
    a.refresh_from_db()
    assert a.hat_bearbeiter and not handbuch.zustellbar(a)
    zweites = akte.text_anlegen(akteur, projekt, titel="Zugänge", text="x", handbuch="kapitel")
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel, zweites])
    assert Auftragskapitel.objects.get(auftrag=a, unterlage=zweites).fassung == 1
    akte.entscheidung_eintragen(
        akteur, projekt, entscheidung="Kein Server.", kapitel=kapitel, neu="Kein Serverbetrieb."
    )
    html = owner_client.get(reverse("auftrag_detail", args=[a.pk])).content.decode()
    assert "Grundlage geändert" in html
    assert "die Werkbank erfährt die Änderung nicht von selbst" in html
    assert "bekommt die Änderung mit seiner nächsten Meldung" not in html


def test_liste_nennt_kein_kapitel_das_nicht_gilt(owner_client, akteur, projekt, projekt_b, kapitel):
    """„Vorgeschlagene Änderung an U-n“ steht nur bei einem echten Vorschlag dieses Projekts."""
    e = akte.entscheidung_eintragen(akteur, projekt, entscheidung="Gilt in beiden Projekten.")
    e.betroffene_projekte.add(projekt_b)
    Entscheidung.objects.filter(pk=e.pk).update(kapitel=kapitel, eingearbeitet_fassung=1)
    akte.text_anlegen(akteur, projekt_b, titel="Betrieb B", text="B läuft.", handbuch="kapitel")
    fremd = _wissen(owner_client, projekt_b)
    assert "Gilt in beiden Projekten." in fremd
    assert "Vorgeschlagene Änderung" not in fremd and "Betrieb und Daten" not in fremd
    # Über das andere Projekt geöffnet: Zurückziehen bleibt abgeschaltet, ohne fremden Titel.
    pfad = reverse("wissen_entscheidung", kwargs={"kennung": projekt_b.kennung, "nummer": e.pk})
    seite = owner_client.get(pfad).content.decode()
    assert "Zurückziehen geht hier nicht" in seite and 'name="zurueckziehen"' not in seite
    assert "Betrieb und Daten" not in seite and projekt.name in seite

    # Im eigenen Projekt: Kapitel herausgenommen, die Entscheidung ist kein Vorschlag.
    akte.text_anlegen(akteur, projekt, titel="Zugänge", text="x", handbuch="kapitel")
    handbuch.kapitel_setzen(akteur, kapitel, "kein")
    eigen = _wissen(owner_client, projekt)
    oben, _, _ = eigen.partition('id="eingearbeitet"')
    assert "Gilt in beiden Projekten." in oben and "Vorgeschlagene Änderung" not in eigen


def test_formular_belegt_nur_einen_echten_vorschlag_vor(owner_client, akteur, projekt, kapitel):
    """Nach dem Herausnehmen des Kapitels lässt sich „Warum“ ändern, ohne alt/neu zu leeren."""
    e = akte.entscheidung_eintragen(
        akteur, projekt, entscheidung="Kein Server.", kapitel=kapitel, neu="Kein Serverbetrieb."
    )
    akte.text_anlegen(akteur, projekt, titel="Zugänge", text="x", handbuch="kapitel")
    handbuch.kapitel_setzen(akteur, kapitel, "kein")
    pfad = reverse("wissen_entscheidung", kwargs={"kennung": projekt.kennung, "nummer": e.pk})
    form = owner_client.get(pfad).context["form"]
    assert not form.initial.get("neu") and form.initial.get("kapitel") is None
    antwort = owner_client.post(
        pfad, {"entscheidung": "Kein Server.", "warum": "Neu begründet.", "stand": e.stand}
    )
    assert antwort.status_code == 302, antwort.content.decode()[:600]
    e.refresh_from_db()
    assert e.warum == "Neu begründet."
