"""Testliste je Projekt: Tests über Nahtstellen anlegen, ändern, außer Betrieb und fällig setzen.

Ein Test ist ein Eintrag ``T-<n>`` je Projekt. „Gehört zu“ sind Module, Arbeitsorte und
Pfadmuster des Projekts; alle drei leer heißt ganzes Projekt. Gleiche Regeln wie ``akte``:
Befugnis zuerst, eine kurze Transaktion, je Änderung eine ``Objektversion`` und ein Ereignis im
selben Commit, Verweise nur ins eigene Projekt. Ein Test wird nie gelöscht.

Fällig (KIPM-51) wird ein Test durch eine Änderung, nie durch eine Anzahl oder Zeit: neu
angelegt, Ausführung oder „gehört zu“ geändert, ein passender Auftrag erledigt
(``faellig_setzen`` aus ``dienst.ergebnis_einreichen``), ein Meilenstein vollständig erledigt,
eine gemeldete Änderung ohne Auftrag (``aenderung_melden``, KIPM-65).
„Fällig“ ist ein Zustand, keine Warteschlange: ein schon fälliger Test bleibt unverändert fällig
seit der ersten Änderung. Fällig werden ändert die ``revision`` nicht (keine Planänderung).

Läuft ein Test gerade, bleibt der Zustand „läuft“; nur ``faellig_seit`` und ``faellig_grund``
merken sich die neue Änderung. Daran hält sich der Testlauf: Beginnen leert beide Felder; steht
beim Ergebnis wieder etwas darin, ist der Test danach fällig statt bestanden.

Testläufe (KIPM-52): Wer einen Test ausführt, meldet den Beginn (``lauf_beginnen``, Zustand
„läuft“) und das Ergebnis (``lauf_ergebnis``, „bestanden“ oder „fehlgeschlagen“); je Lauf ein
``Testlauf``. KI-PM führt nichts aus und prüft die Angaben nicht, verlangt aber den Lauf aus dem
Beginn, Befehl, Stand (Commit) und Ausgang. Ein fehlgeschlagener Lauf ändert keinen Auftrag und
legt kein Issue an.
„Läuft“ ohne Ergebnis nach ``STILL_STUNDEN`` weist ``zustand_jetzt`` als fällig aus, ohne zu
speichern; dann darf ein neuer Lauf beginnen, der alte bleibt als Eintrag ohne Ergebnis stehen.

Erinnerungen (KIPM-54): Damit eine KI von selbst an Tests denkt, gibt KI-PM ihr die Testliste in
den Antworten mit, die sie ohnehin liest: beim Sitzungsstart (``fuer_sitzungsstart``), in der
Auftragsliste eines Projekts (``fuer_auftragsliste``, KIPM-63), beim Anlegen und Planen
(``fuer_planung``), beim Übernehmen (``fuer_auftrag``), beim Ergebnis (``fuer_ergebnis``) und nach
einem Testlauf (``hinweis_nach_lauf``). Alle sechs lesen nur.

Änderung ohne Auftrag (KIPM-65): Ein Commit ohne Auftrag ändert in KI-PM nichts, ein Test bliebe
auf „bestanden“ für einen Stand, den es im Ordner nicht mehr gibt. Wer so ändert oder es bemerkt,
meldet Dateien und Stand (``aenderung_melden``); die Antwort nennt die fälligen Tests
(``fuer_aenderung``, liest nur). KI-PM sieht den Ordner weiterhin nicht.
Damit eine Änderung von Hand trotzdem auffällt, nennt der Sitzungsstart die bestandenen Tests mit
dem Stand ihres letzten Laufs (``bestanden_fuer_sitzungsstart``, KIPM-66, liest nur); der Start-Hook
``kipm_start.py`` vergleicht ihn mit den Commits im Ordner und fordert zur Meldung auf.

Überblick (KIPM-55): Was Fred im Kasten „Tests“ sieht, stellt ``fuer_ueberblick`` zusammen, mit
dem Zustand aus ``zustand_jetzt`` und jedem Lauf samt Nummer. Zu tun hat er nur bei einem fälligen
Test von Hand etwas: ``von_hand_melden`` ist dort Beginn und Ergebnis in einem Schritt.

Tafel und „Wartet auf dich“ (KIPM-56): ``fuer_tafel`` wählt die Karten der Sonderspalte „Tests“
(fehlgeschlagen, fällig, läuft), ``wartet_auf_dich`` die Tests, die auf Fred warten
(fehlgeschlagene und fällige Tests von Hand). Beide lesen nur; ``akte.wartet_liste`` und der
Sitzungsstart der Chats nennen weiter keine Tests (dafür gibt es ``fuer_sitzungsstart``).

Dieses Modul ist die einzige Stelle für die Regeln der Testliste.
"""

import re
from collections.abc import Iterable
from datetime import timedelta
from pathlib import PurePosixPath

from django.db import transaction
from django.db.models import Count, Max
from django.utils import timezone

from .akte import _bereinigt, _erwartet, _gleiches_projekt, _owner_oder_chat, _version
from .dienst import (
    STILL_STUNDEN,
    Akteur,
    DienstFehler,
    KeinZugriff,
    Konflikt,
    _ereignis,
    _projekt_sichtbar,
    modul_teilbaum,
)
from .models import (
    Arbeitsort,
    Auftrag,
    Ergebnis,
    Modul,
    Projekt,
    Test,
    Testlauf,
    WerkbankInstanz,
)

HOECHSTENS_PFADMUSTER = 20
PFADMUSTER_LAENGE = 200
# Von der gemeldeten Ausgabe eines Laufs bleibt das Ende: dort steht das Ergebnis.
AUSGABE_LAENGE = 4000
# Ändert ein Auftrag nur solche Dateien, wird durch ihn kein Test fällig.
DOKUMENTE = (".md", ".txt")
_GEHOERT_ZU = ("module", "arbeitsorte", "pfadmuster")
_KENNUNG = re.compile(r"(?:T-)?([1-9][0-9]{0,8})", re.IGNORECASE)


# --- Lesen ------------------------------------------------------------------------------------


def als_daten(test: Test) -> dict:
    """Alle Angaben eines Tests; so steht er in der Objektversion und in Antworten."""
    return {
        "kennung": test.kennung,
        "name": test.name,
        "beschreibung": test.beschreibung,
        "module": sorted(m.kennung for m in test.module.all()),
        "arbeitsorte": sorted(o.kennung for o in test.arbeitsorte.all()),
        "pfadmuster": list(test.pfadmuster),
        "ausfuehrung": test.ausfuehrung,
        "art": test.art,
        "zustand": test.zustand,
        "grund": test.grund,
        "faellig_seit": test.faellig_seit.isoformat() if test.faellig_seit else None,
        "faellig_grund": test.faellig_grund,
        "revision": test.revision,
    }


def liste(akteur: Akteur, projekt: Projekt) -> list[Test]:
    """Alle Tests des Projekts nach Nummer, auch die nicht mehr gebrauchten."""
    _projekt_sichtbar(akteur, projekt)
    return list(Test.objects.filter(projekt=projekt).prefetch_related("module", "arbeitsorte"))


def holen(akteur: Akteur, projekt: Projekt, kennung) -> Test:
    """``T-3``, ``t-3`` oder ``3``; Fremdes und Unbekanntes gilt als nicht vorhanden."""
    _projekt_sichtbar(akteur, projekt)
    treffer = _KENNUNG.fullmatch(str(kennung if kennung is not None else "").strip())
    test = (
        Test.objects.filter(projekt=projekt, nummer=int(treffer.group(1))).first()
        if treffer
        else None
    )
    if test is None:
        raise KeinZugriff("Nicht gefunden.")
    return test


# --- Angaben prüfen ---------------------------------------------------------------------------


def _name(wert) -> str:
    text = str(wert or "").strip()
    if not text:
        raise DienstFehler("Der Name des Tests darf nicht leer sein.")
    if len(text) > Test._meta.get_field("name").max_length:
        raise DienstFehler("Der Name des Tests ist zu lang (höchstens 160 Zeichen).")
    return text


def _ausfuehrung(wert) -> str:
    text = str(wert or "").strip()
    if not text:
        raise DienstFehler(
            "Die Ausführung fehlt: der Befehl, oder bei einem Test von Hand die Schritte."
        )
    return text


def _art(wert) -> str:
    if wert not in dict(Test.ARTEN):
        raise DienstFehler("Unbekannte Art: erlaubt sind „automatisch“ und „hand“ (von Hand).")
    return wert


def _als_liste(werte, was: str) -> list:
    """Eine Liste bleibt eine Liste; alles, was keine Folge ist, wird abgelehnt statt geraten."""
    if werte is None:
        return []
    if isinstance(werte, str) or not isinstance(werte, Iterable):
        raise DienstFehler(f"{was}: Erwartet wird eine Liste.")
    return list(werte)


def _pfadmuster(werte) -> list[str]:
    """Bereinigt, ohne Leere und Doppelte, Reihenfolge der Eingabe; ein Text ist ein Muster je
    Zeile."""
    werte = werte.splitlines() if isinstance(werte, str) else _als_liste(werte, "Pfadmuster")
    muster = list(dict.fromkeys(str(w).strip() for w in werte if str(w).strip()))
    if len(muster) > HOECHSTENS_PFADMUSTER:
        raise DienstFehler(f"Zu viele Pfadmuster (höchstens {HOECHSTENS_PFADMUSTER}).")
    if any(len(m) > PFADMUSTER_LAENGE for m in muster):
        raise DienstFehler(f"Ein Pfadmuster ist zu lang (höchstens {PFADMUSTER_LAENGE} Zeichen).")
    return muster


def _gehoert_zu(projekt: Projekt, modell, werte, schon=()) -> list:
    """Module oder Arbeitsorte als Objekt oder Kennung; nur aus diesem Projekt.

    Ein Verweis in ein anderes Projekt und eine unbekannte Kennung sind gleichermaßen „Nicht
    gefunden.“ (keine Existenzdetails). Ein einzelner Text oder ein einzelnes Objekt ist eine
    Angabe. Aktiv und bestätigt gilt nach dem Stand der Datenbank, nicht nach dem übergebenen
    Objekt, und nur für neu Dazugenommenes: was dem Test schon zugeordnet ist (``schon``), bleibt
    stehen, auch wenn es inzwischen abgeschaltet wurde.
    """
    name = "Module" if modell is Modul else "Arbeitsorte"
    werte = [werte] if isinstance(werte, str | modell) else _als_liste(werte, name)
    objekte = []
    for wert in werte:
        if isinstance(wert, modell):
            _gleiches_projekt(projekt, wert)
            suche = {"pk": wert.pk}
        else:
            suche = {"kennung": str(wert).strip()}
        objekt = modell.objects.filter(projekt=projekt, **suche).first()
        if objekt is None:
            raise KeinZugriff("Nicht gefunden.")
        if objekt not in objekte:
            objekte.append(objekt)
    for objekt in objekte:
        if objekt in schon:
            continue
        if not objekt.aktiv:
            raise DienstFehler(f"{modell.__name__} {objekt.kennung} ist nicht aktiv.")
        if modell is Arbeitsort and not objekt.bestaetigt:
            raise DienstFehler(
                f"Arbeitsort {objekt.kennung} ist noch nicht bestätigt; er gilt erst nach "
                "Freds Übernahme."
            )
    return objekte


def _nicht_ausser_betrieb(test: Test) -> None:
    if test.zustand == Test.NICHT_MEHR_GEBRAUCHT:
        raise Konflikt(
            f"{test.kennung} wird nicht mehr gebraucht und bleibt unverändert. "
            "Für einen neuen Bedarf einen neuen Test anlegen."
        )


# --- Fällig werden ------------------------------------------------------------------------------

_FAELLIG_FELDER = ["zustand", "faellig_seit", "faellig_grund"]


def _faellig_merken(test: Test, grund: str) -> bool:
    """Setzt die Felder, ohne zu speichern. ``False``: nichts zu tun, weil der Test außer Betrieb
    ist oder die Fälligkeit schon ansteht (bündeln)."""
    if test.zustand in (Test.NICHT_MEHR_GEBRAUCHT, Test.FAELLIG):
        return False
    if test.zustand == Test.LAEUFT:
        if test.faellig_seit is not None:
            return False
    else:
        test.zustand = Test.FAELLIG
    test.faellig_seit = timezone.now()
    test.faellig_grund = grund[: Test._meta.get_field("faellig_grund").max_length]
    return True


_VOLLER_PFAD = re.compile(r"/|[A-Za-z]:/")


def _pfad(text) -> str:
    """Einheitliche Schreibweise: Schrägstriche, ohne ``./`` vorn und ohne Schrägstrich außen."""
    pfad = str(text).strip().replace("\\", "/")
    while pfad.startswith("./"):
        pfad = pfad[2:]
    return pfad.strip("/")


def muster_passt(muster: str, pfad: str) -> bool:
    """Passt die Datei zum Pfadmuster? ``*`` bleibt in einem Ordner, ``**`` reicht über Ordner;
    ein Ordnername meint alles darunter; ein Muster ohne Ordner meint den Dateinamen in jedem
    Ordner (wie bei ``.gitignore``). Groß- und Kleinschreibung und der Windows-Trenner sind egal.
    Bei einem vollen Pfad (``C:\\…`` oder ``/…``) ist der Ordner des Projekts unbekannt; dann
    zählt das Ende des Pfads. Im Zweifel lieber fällig."""
    roh = str(pfad).strip().replace("\\", "/")
    ende_zaehlt = _VOLLER_PFAD.match(roh) is not None
    muster, pfad = _pfad(muster), _pfad(roh)
    if not muster or not pfad:
        return False
    ueberall = ende_zaehlt or "/" not in muster
    datei = PurePosixPath(pfad)
    if datei.full_match(muster, case_sensitive=False):
        return True
    if ueberall and datei.full_match("**/" + muster, case_sensitive=False):
        return True
    klein, ordner = "/" + pfad.casefold(), "/" + muster.casefold() + "/"
    return klein.startswith(ordner) or (ende_zaehlt and ordner in klein)


def _pfade(zeilen: Iterable[str]) -> list[str]:
    """Aus „pfad@commit“; mehrere Einträge in einer Zeile sind mit Komma oder Strichpunkt
    getrennt. Ein ``@`` mitten im Pfad (``@types/…``) gehört zum Pfad."""
    pfade = []
    for zeile in zeilen:
        for eintrag in re.split(r"[,;]", zeile):
            pfad, at, rest = eintrag.strip().rpartition("@")
            pfad = pfad if at and "/" not in rest and "\\" not in rest else eintrag
            if pfad.strip():
                pfade.append(pfad.strip())
    return pfade


def _geaenderte_dateien(ergebnis: Ergebnis) -> list[str]:
    return _pfade(ergebnis.dateiliste)


def _modul_mit_eltern(modul: Modul | None) -> set[int]:
    """Eine Änderung in einem Untermodul ist eine Änderung im Modul darüber."""
    kennt: set[int] = set()
    while modul is not None and modul.pk not in kennt:
        kennt.add(modul.pk)
        modul = modul.eltern
    return kennt


def _meilenstein_vollstaendig(auftrag: Auftrag):
    """Der Meilenstein des eben erledigten Auftrags, wenn dort nichts mehr offen ist."""
    if auftrag.meilenstein_id is None:
        return None
    offen = (
        Auftrag.objects.filter(meilenstein_id=auftrag.meilenstein_id)
        .exclude(pk=auftrag.pk)
        .exclude(zustand__in=(Auftrag.ERLEDIGT, Auftrag.ABGEBROCHEN))
    )
    return None if offen.exists() else auftrag.meilenstein


def _passt(test: Test, module: set[int], arbeitsort: int | None, dateien: list[str] | None) -> bool:
    """Modul oder Arbeitsort des Auftrags steht in „gehört zu“ (oder dort steht kein Teil); gibt
    es Pfadmuster, muss zusätzlich eine geänderte Datei passen. ``dateien=None``: nicht prüfbar."""
    zu_modulen = {m.pk for m in test.module.all()}
    zu_orten = {o.pk for o in test.arbeitsorte.all()}
    teil = not (zu_modulen or zu_orten) or bool(zu_modulen & module) or arbeitsort in zu_orten
    if not teil or dateien is None or not test.pfadmuster:
        return teil
    return any(muster_passt(m, d) for m in test.pfadmuster for d in dateien)


def _in_betrieb(projekt: Projekt) -> list[Test]:
    """Die Testliste des Projekts nach Nummer, ohne die nicht mehr gebrauchten Tests."""
    return list(
        Test.objects.filter(projekt=projekt)
        .exclude(zustand=Test.NICHT_MEHR_GEBRAUCHT)
        .prefetch_related("module", "arbeitsorte")
    )


def _beruehrt(
    akteur: Akteur, auftrag: Auftrag, ergebnis: Ergebnis, tests: list[Test]
) -> tuple[list[Test], str]:
    """Welche der Tests ein erledigter Auftrag berührt, und der Grund, der dann an ihnen steht.
    Die eine Regel für ``faellig_setzen`` und für die Antwort auf das Ergebnis
    (``fuer_ergebnis``)."""
    if not tests:
        return [], ""
    meilenstein = _meilenstein_vollstaendig(auftrag)
    if meilenstein is not None:
        return tests, f"Meilenstein „{meilenstein.name}“ vollständig erledigt"
    von_werkbank = (
        akteur.bindung is not None
        and WerkbankInstanz.objects.filter(bindung=akteur.bindung).exists()
    )
    # Keine lesbare Datei in der Meldung heißt nicht prüfbar, nicht „nur Dokumente“.
    dateien = None if von_werkbank else (_geaenderte_dateien(ergebnis) or None)
    if dateien is not None and all(d.casefold().endswith(DOKUMENTE) for d in dateien):
        return [], ""
    module = _modul_mit_eltern(auftrag.modul)
    arbeitsort = auftrag.aktuelle_revision.arbeitsort_id
    passend = [t for t in tests if _passt(t, module, arbeitsort, dateien)]
    return passend, f"{auftrag.nummer} erledigt"


def faellig_setzen(akteur: Akteur, auftrag: Auftrag, ergebnis: Ergebnis) -> list[Test]:
    """Ein Auftrag ist erledigt: die passenden Tests seines Projekts werden fällig.

    Aufgerufen nur aus dem Erledigt-Zweig von ``dienst.ergebnis_einreichen``, in dessen
    Transaktion; darüber schließt auch die Werkbank ab. Der Auftrag bleibt unverändert. Nennt das
    Ergebnis nur Dokumente (``DOKUMENTE``), wird durch den Auftrag nichts fällig. Die Werkbank
    meldet Pakete statt Dateien: dort entfällt beides, Pfadmuster gelten als passend; ebenso,
    wenn sich aus der Meldung keine Datei lesen lässt. Ist mit
    diesem Auftrag sein Meilenstein vollständig erledigt, werden alle Tests des Projekts fällig.
    Zurück kommen die Tests, die dadurch neu fällig wurden.
    """
    projekt = auftrag.projekt
    tests, grund = _beruehrt(akteur, auftrag, ergebnis, _in_betrieb(projekt))
    return _faellig_speichern(akteur, projekt, tests, grund)


def _faellig_speichern(akteur: Akteur, projekt: Projekt, tests: list[Test], grund: str) -> list:
    """Setzt die Tests fällig, je Test eine ``Objektversion`` und ein Ereignis; in der Transaktion
    des Aufrufers. Zurück kommen die Tests, die dadurch neu fällig wurden."""
    gesetzt = []
    for test in tests:
        if not _faellig_merken(test, grund):
            continue
        test.save(update_fields=_FAELLIG_FELDER)
        version = _version(akteur, projekt, "Test", test, als_daten(test))
        _ereignis(
            akteur,
            projekt=projekt,
            objekt_typ="Test",
            objekt_kennung=test.kennung,
            ereignis="Test fällig",
            anlass=grund,
            revision=str(test.revision),
            version=version,
        )
        gesetzt.append(test)
    return gesetzt


# --- Änderung ohne Auftrag (KIPM-65) --------------------------------------------------------------

HOECHSTENS_DATEIEN = 500
_COMMIT = re.compile(r"[0-9a-f]{7,40}")


def _gleicher_stand(a: str, b: str) -> bool:
    """Derselbe Commit, auch einmal kurz und einmal lang geschrieben. Alles andere (etwa „abc1234
    mit ungesicherten Änderungen“) ist nur bei gleichem Wortlaut derselbe Stand."""
    a, b = a.strip().casefold(), b.strip().casefold()
    if a == b:
        return bool(a)
    kurz, lang = sorted((a, b), key=len)
    return bool(_COMMIT.fullmatch(kurz) and _COMMIT.fullmatch(lang) and lang.startswith(kurz))


def _aenderung_angaben(dateien, stand) -> tuple[list[str], str]:
    pfade = _pfade(str(d) for d in _als_liste(dateien, "Dateien"))
    if not pfade:
        raise DienstFehler("Die Dateien fehlen: Welche Dateien wurden geändert?")
    if len(pfade) > HOECHSTENS_DATEIEN:
        raise DienstFehler(
            f"Zu viele Dateien (höchstens {HOECHSTENS_DATEIEN}); melde die Änderung in "
            "mehreren Teilen."
        )
    stand = _bereinigt(str(stand or "")).strip()
    if not stand:
        raise DienstFehler("Der Stand fehlt: Auf welchem Commit liegt die Änderung?")
    if len(stand) > Testlauf._meta.get_field("stand").max_length:
        raise DienstFehler("Der Stand ist zu lang (höchstens 80 Zeichen); gemeint ist der Commit.")
    return pfade, stand


def _auf_stand_gelaufen(test: Test, stand: str) -> bool:
    """Der letzte Lauf hat ein Ergebnis und lief schon auf dem gemeldeten Stand."""
    lauf = letzter_lauf(test)
    return (
        lauf is not None and lauf.ausgang != Testlauf.LAEUFT and _gleicher_stand(lauf.stand, stand)
    )


def _von_aenderung_beruehrt(tests: list[Test], dateien: list[str], stand: str) -> list[Test]:
    """Welche Tests eine gemeldete Änderung berührt. Den Teil (Modul, Arbeitsort) einer Änderung
    ohne Auftrag kennt KI-PM nicht, also entscheiden allein die Pfadmuster; ein Test ohne
    Pfadmuster gilt als berührt (im Zweifel lieber fällig). Nur Dokumente berühren nichts, und
    ein Test, der auf diesem Stand schon gelaufen ist, behält sein Ergebnis."""
    if all(d.casefold().endswith(DOKUMENTE) for d in dateien):
        return []
    return [
        t
        for t in tests
        if (not t.pfadmuster or any(muster_passt(m, d) for m in t.pfadmuster for d in dateien))
        and not _auf_stand_gelaufen(t, stand)
    ]


def aenderung_melden(akteur: Akteur, projekt: Projekt, *, dateien, stand) -> list[Test]:
    """Code wurde ohne Auftrag geändert: die passenden Tests werden fällig.

    Melden darf der Chat des Projekts oder der Owner, mit den geänderten Dateien und dem Stand
    (Commit), auf dem die Änderung liegt; auch nachträglich und für fremde Änderungen. KI-PM sieht
    den Ordner nicht und prüft die Angaben nicht. Welche Tests es trifft, steht in
    ``_von_aenderung_beruehrt``. Zurück kommen die Tests, die dadurch neu fällig wurden.
    """
    _owner_oder_chat(akteur, projekt, "Änderungen melden")
    pfade, stand = _aenderung_angaben(dateien, stand)
    with transaction.atomic():
        tests = _von_aenderung_beruehrt(_in_betrieb(projekt), pfade, stand)
        return _faellig_speichern(akteur, projekt, tests, f"Änderung ohne Auftrag, Stand {stand}")


# --- Ändern -----------------------------------------------------------------------------------


def anlegen(
    akteur: Akteur,
    projekt: Projekt,
    *,
    name: str,
    ausfuehrung: str,
    beschreibung: str = "",
    art: str = Test.AUTOMATISCH,
    module=(),
    arbeitsorte=(),
    pfadmuster=(),
) -> Test:
    """Der Chat des Projekts nach Freds Ja oder Fred von Hand; beide über diesen Dienst."""
    _owner_oder_chat(akteur, projekt, "Tests anlegen")
    name, ausfuehrung, art = _name(name), _ausfuehrung(ausfuehrung), _art(art)
    muster = _pfadmuster(pfadmuster)
    with transaction.atomic():
        zu_modulen = _gehoert_zu(projekt, Modul, module)
        zu_orten = _gehoert_zu(projekt, Arbeitsort, arbeitsorte)
        nummer = (Test.objects.filter(projekt=projekt).aggregate(m=Max("nummer"))["m"] or 0) + 1
        test = Test(
            projekt=projekt,
            nummer=nummer,
            name=name,
            beschreibung=str(beschreibung or "").strip(),
            ausfuehrung=ausfuehrung,
            art=art,
            pfadmuster=muster,
        )
        _faellig_merken(test, "neu angelegt")
        test.save()
        test.module.set(zu_modulen)
        test.arbeitsorte.set(zu_orten)
        version = _version(akteur, projekt, "Test", test, als_daten(test))
        _ereignis(
            akteur,
            projekt=projekt,
            objekt_typ="Test",
            objekt_kennung=test.kennung,
            ereignis="Test angelegt",
            anlass=test.name,
            revision="1",
            version=version,
        )
    return test


def aendern(
    akteur: Akteur,
    test: Test,
    *,
    erwartete_revision: int | None,
    name: str | None = None,
    beschreibung: str | None = None,
    ausfuehrung: str | None = None,
    art: str | None = None,
    module=None,
    arbeitsorte=None,
    pfadmuster=None,
) -> Test:
    """Nur Angegebenes ändert sich; eine leere Liste bei „gehört zu“ entfernt die Zuordnung."""
    _owner_oder_chat(akteur, test.projekt, "Tests ändern")
    with transaction.atomic():
        test = Test.objects.select_related("projekt").get(pk=test.pk)
        _erwartet(test.revision, erwartete_revision, test.kennung)
        _nicht_ausser_betrieb(test)
        vorher = als_daten(test)
        if name is not None:
            test.name = _name(name)
        if beschreibung is not None:
            test.beschreibung = str(beschreibung).strip()
        if ausfuehrung is not None:
            test.ausfuehrung = _ausfuehrung(ausfuehrung)
        if art is not None:
            test.art = _art(art)
        if pfadmuster is not None:
            test.pfadmuster = _pfadmuster(pfadmuster)
        zu_modulen = (
            None
            if module is None
            else _gehoert_zu(test.projekt, Modul, module, schon=list(test.module.all()))
        )
        zu_orten = (
            None
            if arbeitsorte is None
            else _gehoert_zu(
                test.projekt, Arbeitsort, arbeitsorte, schon=list(test.arbeitsorte.all())
            )
        )
        nachher = dict(
            als_daten(test),
            **({} if zu_modulen is None else {"module": sorted(m.kennung for m in zu_modulen)}),
            **({} if zu_orten is None else {"arbeitsorte": sorted(o.kennung for o in zu_orten)}),
        )
        if nachher == vorher:
            return test
        gruende = [
            "Ausführung" if nachher["ausfuehrung"] != vorher["ausfuehrung"] else "",
            "„gehört zu“" if any(nachher[f] != vorher[f] for f in _GEHOERT_ZU) else "",
        ]
        if any(gruende):
            _faellig_merken(test, " und ".join(g for g in gruende if g) + " geändert")
        test.revision += 1
        test.save()
        if zu_modulen is not None:
            test.module.set(zu_modulen)
        if zu_orten is not None:
            test.arbeitsorte.set(zu_orten)
        version = _version(akteur, test.projekt, "Test", test, als_daten(test))
        _ereignis(
            akteur,
            projekt=test.projekt,
            objekt_typ="Test",
            objekt_kennung=test.kennung,
            ereignis="Test geändert",
            anlass=test.name,
            revision=str(test.revision),
            version=version,
        )
    return test


def nicht_mehr_gebraucht(
    akteur: Akteur, test: Test, *, erwartete_revision: int | None, grund: str
) -> Test:
    """Außer Betrieb setzen statt löschen; der Grund ist Pflicht und steht im Verlauf."""
    _owner_oder_chat(akteur, test.projekt, "Tests außer Betrieb setzen")
    grund = str(grund or "").strip()
    if not grund:
        raise DienstFehler("Der Grund fehlt: Warum wird der Test nicht mehr gebraucht?")
    with transaction.atomic():
        test = Test.objects.select_related("projekt").get(pk=test.pk)
        _erwartet(test.revision, erwartete_revision, test.kennung)
        _nicht_ausser_betrieb(test)
        test.zustand = Test.NICHT_MEHR_GEBRAUCHT
        test.grund = grund
        test.faellig_seit, test.faellig_grund = None, ""
        test.revision += 1
        test.save()
        version = _version(akteur, test.projekt, "Test", test, als_daten(test))
        _ereignis(
            akteur,
            projekt=test.projekt,
            objekt_typ="Test",
            objekt_kennung=test.kennung,
            ereignis="Test nicht mehr gebraucht",
            anlass=f"{test.name}: {grund}",
            revision=str(test.revision),
            version=version,
        )
    return test


# --- Testläufe --------------------------------------------------------------------------------


def letzter_lauf(test: Test) -> Testlauf | None:
    return test.laeufe.order_by("-id").first()


def _ohne_ergebnis(lauf: Testlauf | None, jetzt=None) -> bool:
    """Der Lauf ist seit ``STILL_STUNDEN`` gemeldet, ein Ergebnis kam nicht."""
    return (
        lauf is not None
        and lauf.ausgang == Testlauf.LAEUFT
        and (jetzt or timezone.now()) - lauf.begonnen_am >= timedelta(hours=STILL_STUNDEN)
    )


def zustand_jetzt(test: Test, jetzt=None) -> str:
    """Der Zustand für die Anzeige: „läuft“ ohne Ergebnis nach ``STILL_STUNDEN`` gilt wieder als
    fällig. Gespeichert wird dabei nichts."""
    if test.zustand == Test.LAEUFT and _ohne_ergebnis(letzter_lauf(test), jetzt):
        return Test.FAELLIG
    return test.zustand


def lauf_beginnen(akteur: Akteur, test: Test) -> Testlauf:
    """Den Beginn eines Laufs melden: der Chat des Projekts oder der Owner. Geht aus jedem
    Zustand außer „nicht mehr gebraucht“; läuft schon einer, erst nach ``STILL_STUNDEN`` ohne
    Ergebnis. Der Lauf nimmt die Fälligkeit auf: ``faellig_seit`` und ``faellig_grund`` sind
    danach leer, bis eine neue Änderung kommt."""
    _owner_oder_chat(akteur, test.projekt, "Testläufe melden")
    with transaction.atomic():
        test = Test.objects.select_related("projekt").get(pk=test.pk)
        _nicht_ausser_betrieb(test)
        offen = letzter_lauf(test)
        abgeloest = ""
        if test.zustand == Test.LAEUFT and offen is not None and offen.ausgang == Testlauf.LAEUFT:
            if not _ohne_ergebnis(offen):
                raise Konflikt(
                    f"{test.kennung} läuft schon (seit "
                    f"{timezone.localtime(offen.begonnen_am):%d.%m.%Y %H:%M}, gemeldet von "
                    f"{offen.gemeldet_von}). Erst das Ergebnis melden; nach {STILL_STUNDEN} "
                    "Stunden ohne Ergebnis darf ein neuer Lauf beginnen."
                )
            abgeloest = f"; der Lauf von {offen.gemeldet_von} blieb ohne Ergebnis"
        lauf = Testlauf.objects.create(
            test=test, gemeldet_von=akteur.name, benutzer=akteur.benutzer, bindung=akteur.bindung
        )
        test.zustand = Test.LAEUFT
        test.faellig_seit, test.faellig_grund = None, ""
        test.save(update_fields=_FAELLIG_FELDER)
        version = _version(akteur, test.projekt, "Test", test, als_daten(test))
        _ereignis(
            akteur,
            projekt=test.projekt,
            objekt_typ="Test",
            objekt_kennung=test.kennung,
            ereignis="Testlauf begonnen",
            anlass=test.name + abgeloest,
            revision=str(test.revision),
            version=version,
        )
    return lauf


def _gemeinter_lauf(test: Test, offen: Testlauf | None, lauf) -> None:
    """Der genannte Lauf muss der letzte des Tests sein: Ein spätes Ergebnis für einen abgelösten
    Lauf wird nicht dem neuen zugeschrieben."""
    try:
        nummer = lauf.pk if isinstance(lauf, Testlauf) else int(lauf)
    except (TypeError, ValueError):
        nummer = None
    if nummer is None or not test.laeufe.filter(pk=nummer).exists():
        raise KeinZugriff("Nicht gefunden.")
    if offen is None or offen.pk != nummer:
        raise Konflikt(
            f"Dieser Lauf von {test.kennung} wurde durch einen neueren abgelöst; sein Ergebnis "
            "wird nicht mehr angenommen."
        )


def lauf_ergebnis(
    akteur: Akteur,
    test: Test,
    *,
    ausgang: str,
    lauf=None,
    befehl: str = "",
    stand: str = "",
    ausgabe: str = "",
) -> Testlauf:
    """Das Ergebnis eines Laufs melden; es wird nur mit Lauf (Eintrag oder Nummer aus dem
    Beginn), Befehl, Stand (Commit) und Ausgang angenommen. Ob die Angaben stimmen, prüft KI-PM
    nicht. Bei einem Test von Hand, den ein Mensch meldet, genügen Lauf und Ausgang. Der Lauf ist
    Pflicht, weil nach ``STILL_STUNDEN`` ein anderer neu beginnen darf: ohne ihn schlösse ein
    spätes Ergebnis den fremden Lauf ab. Kam während des Laufs eine neue Änderung, ist der Test
    danach wieder fällig; der Lauf selbst bleibt mit seinem Ausgang stehen. Kein Auftrag ändert
    sich, bei „fehlgeschlagen“ entsteht kein Issue."""
    _owner_oder_chat(akteur, test.projekt, "Testläufe melden")
    with transaction.atomic():
        test = Test.objects.select_related("projekt").get(pk=test.pk)
        offen = letzter_lauf(test)
        if lauf is not None:
            _gemeinter_lauf(test, offen, lauf)
        if offen is None or offen.ausgang != Testlauf.LAEUFT:
            raise Konflikt(f"{test.kennung} läuft nicht. Zuerst den Beginn melden.")
        if lauf is None:
            raise DienstFehler(
                "Der Lauf fehlt: Welcher Lauf ist gemeint? Seine Nummer steht in der Antwort "
                "auf den Beginn."
            )
        von_hand = test.art == Test.VON_HAND and akteur.ist_mensch
        ausgang = str(ausgang or "").strip().lower()
        if ausgang not in (Testlauf.BESTANDEN, Testlauf.FEHLGESCHLAGEN):
            raise DienstFehler(
                "Der Ausgang fehlt oder ist unbekannt: erlaubt sind „bestanden“ und "
                "„fehlgeschlagen“."
            )
        befehl = _bereinigt(str(befehl or "")).strip()
        stand = _bereinigt(str(stand or "")).strip()
        if not befehl and not von_hand:
            raise DienstFehler("Der Befehl fehlt: Womit wurde der Test ausgeführt?")
        if not stand and not von_hand:
            raise DienstFehler("Der Stand fehlt: Auf welchem Commit lief der Test?")
        if len(stand) > Testlauf._meta.get_field("stand").max_length:
            raise DienstFehler(
                "Der Stand ist zu lang (höchstens 80 Zeichen); gemeint ist der Commit."
            )
        offen.ausgang = ausgang
        offen.befehl = befehl or "von Hand"
        offen.stand = stand
        offen.ausgabe = _bereinigt(str(ausgabe or "")).strip()[-AUSGABE_LAENGE:]
        offen.beendet_am = timezone.now()
        offen.gemeldet_von, offen.benutzer, offen.bindung = (
            akteur.name,
            akteur.benutzer,
            akteur.bindung,
        )
        offen.save()
        ereignis = "Test bestanden" if ausgang == Testlauf.BESTANDEN else "Test fehlgeschlagen"
        if test.zustand == Test.LAEUFT:
            if test.faellig_seit is not None:
                test.zustand = Test.FAELLIG
                ereignis += ", wieder fällig"
            else:
                test.zustand = (
                    Test.BESTANDEN if ausgang == Testlauf.BESTANDEN else Test.FEHLGESCHLAGEN
                )
            test.save(update_fields=["zustand"])
        version = _version(akteur, test.projekt, "Test", test, als_daten(test))
        _ereignis(
            akteur,
            projekt=test.projekt,
            objekt_typ="Test",
            objekt_kennung=test.kennung,
            ereignis=ereignis,
            anlass=f"Stand {stand or 'ohne Angabe'}: {offen.befehl}"[:200],
            revision=str(test.revision),
            version=version,
        )
    return offen


# --- Erinnerungen an die KI (KIPM-54) -----------------------------------------------------------
# Was KI-PM in den Antworten mitgibt, die eine KI ohnehin liest. Gelesen wird nur; wer fragen
# darf, hat die Schnittstelle schon geprüft. Texte der Liste sind Projektdaten: ohne Geheimnisse.

ERINNERN_HOECHSTENS = 20
OHNE_LISTE = (
    "Dieses Projekt hat noch keine Testliste. Kläre mit Fred, welche Nahtstellen einen Test "
    "brauchen (der Durchgang von der Bedienung bis zum Ergebnis, die Verbindung zweier Teile, "
    "die Prüfung des ganzen Projekts), und trage sie nach seinem Ja mit kipm_test_anlegen ein."
)
_STEHT_AN = (
    "Diese Tests stehen an. Fällige ausführen und melden (kipm_test_beginnen, die Ausführung "
    "beim Test, dann kipm_test_ergebnis) oder Fred sagen, dass sie offen sind; Tests der "
    "Art hand führt Fred aus. Zu einem fehlgeschlagenen Test Fred ein Issue vorschlagen, wenn "
    "noch keines offen ist."
)
_FRAGE = (
    "Die Testliste des Projekts. Welche dieser Tests berührt der Auftrag? Fehlt ein Test für "
    "eine neue Nahtstelle, ist einer überholt? Dann Fred die Änderung vorschlagen "
    "(kipm_test_anlegen, kipm_test_aendern)."
)
_ZUM_AUFTRAG = (
    "Diese Tests gehören zu diesem Auftrag und werden mit seinem Ergebnis fällig; danach "
    "ausführen und melden. Fehlt einer für das, was du änderst, schlage ihn Fred vor."
)
_KEIN_TEST = (
    "Kein Test der Testliste gehört zu diesem Auftrag. Fehlt einer für das, was du änderst, "
    "schlage ihn Fred vor (kipm_test_anlegen)."
)
_JETZT = (
    "Zu diesem Ergebnis sind Tests fällig. Führe sie jetzt auf dem neuen Stand aus: "
    "kipm_test_beginnen, die Ausführung, dann kipm_test_ergebnis mit lauf, befehl, stand und "
    "ausgang. Tests der Art hand führt Fred aus: sag ihm, welche anstehen."
)
_NACH_AENDERUNG = (
    "Zu dieser Änderung sind Tests fällig. Führe sie jetzt auf dem gemeldeten Stand aus: "
    "kipm_test_beginnen, die Ausführung, dann kipm_test_ergebnis mit lauf, befehl, stand und "
    "ausgang. Tests der Art hand führt Fred aus: sag ihm, welche anstehen."
)


def _kurz(test: Test, *, mit_ausfuehrung: bool = False) -> dict:
    """Ein Test in einer Erinnerung: der Zustand für die Anzeige (``zustand_jetzt``) und der
    letzte Lauf mit seiner Nummer. Die Ausführung nur, wo sie gleich gebraucht wird."""
    lauf = letzter_lauf(test)
    daten = {
        "kennung": test.kennung,
        "name": _bereinigt(test.name),
        "art": test.art,
        "zustand": zustand_jetzt(test),
        "module": sorted(m.kennung for m in test.module.all()),
        "arbeitsorte": sorted(o.kennung for o in test.arbeitsorte.all()),
        "pfadmuster": [_bereinigt(str(m)) for m in test.pfadmuster],
        "faellig_seit": test.faellig_seit.isoformat() if test.faellig_seit else None,
        "faellig_grund": _bereinigt(test.faellig_grund),
        "letzter_lauf": None
        if lauf is None
        else {
            "lauf": lauf.pk,
            "ausgang": lauf.ausgang,
            "stand": lauf.stand,
            "beendet": lauf.beendet_am.isoformat(timespec="minutes") if lauf.beendet_am else None,
        },
    }
    if mit_ausfuehrung:
        daten["ausfuehrung"] = _bereinigt(test.ausfuehrung)
    return daten


def _erinnerung(vorhanden: int, hinweis: str, tests: list[Test], **angaben) -> dict:
    """Die eine Form aller Erinnerungen: ``vorhanden`` zählt die Tests in Betrieb, ``liste`` nennt
    höchstens ``ERINNERN_HOECHSTENS``, ``weitere`` den Rest. Ohne Testliste sagt das der Hinweis."""
    if not vorhanden:
        hinweis, tests = OHNE_LISTE, []
    return {
        "vorhanden": vorhanden,
        "hinweis": hinweis,
        "liste": [_kurz(t, **angaben) for t in tests[:ERINNERN_HOECHSTENS]],
        "weitere": max(len(tests) - ERINNERN_HOECHSTENS, 0),
    }


def _zugeordnete_module(test: Test) -> set[int]:
    """Die Module eines Tests: seine eigenen und die seiner Arbeitsorte."""
    eigene = {m.pk for m in test.module.all()}
    return eigene | {o.modul_id for o in test.arbeitsorte.all() if o.modul_id}


def _im_modul(test: Test, familie: set[int]) -> bool:
    """Gehört der Test zur Sitzung eines Moduls? Zugeordnet ist er seinen Modulen und den Modulen
    seiner Arbeitsorte. Ohne Modul und ohne Arbeitsort oder mit einem Arbeitsort ohne Modul gilt
    er für das ganze Projekt und gehört damit zu jeder Sitzung."""
    module = _zugeordnete_module(test)
    ohne_modul = any(o.modul_id is None for o in test.arbeitsorte.all())
    return not module or ohne_modul or bool(familie & module)


def fuer_sitzungsstart(projekt: Projekt, modul: Modul | None = None) -> dict:
    """Beim Sitzungsstart: die fehlgeschlagenen und die fälligen Tests, oder dass die Testliste
    fehlt. Mit ``modul`` nur die Tests dieses Moduls samt Untermodulen und Modulen darüber und die
    für das ganze Projekt (``_im_modul``); ``ausgeblendet`` zählt, was sonst noch ansteht.
    Jeder Eintrag trägt seine Ausführung: Der Hook ``kipm_start.py`` zeigt sie, damit die KI den
    Test ohne weiteren Abruf ausführen kann. Speichert nichts."""
    tests = _in_betrieb(projekt)
    steht_an = [t for t in tests if zustand_jetzt(t) in (Test.FEHLGESCHLAGEN, Test.FAELLIG)]
    sichtbar = steht_an
    if modul is not None:
        familie = set(modul_teilbaum(modul)) | _modul_mit_eltern(modul)
        sichtbar = [t for t in steht_an if _im_modul(t, familie)]
    sichtbar = sorted(sichtbar, key=lambda t: (t.zustand != Test.FEHLGESCHLAGEN, t.nummer))
    erinnerung = _erinnerung(
        len(tests), _STEHT_AN if sichtbar else "", sichtbar, mit_ausfuehrung=True
    )
    return erinnerung | {"ausgeblendet": len(steht_an) - len(sichtbar)}


BESTANDEN_HOECHSTENS = 50


def bestanden_fuer_sitzungsstart(projekt: Projekt, ort: Arbeitsort | None) -> list[dict]:
    """Für den Start-Hook (KIPM-66): die bestandenen Tests mit Kennung, Stand und Pfadmustern, nach
    Nummer, höchstens ``BESTANDEN_HOECHSTENS``. Bestanden heißt: ``zustand_jetzt`` ist bestanden und
    der letzte Lauf endete bestanden. Nur Tests ohne Arbeitsort und, ist der Arbeitsort der Sitzung
    bekannt, die mit diesem; ein Modul filtert nicht, denn eine Änderung im Ordner kann jeden Test
    des Ordners berühren. Speichert nichts."""
    eintraege = []
    for test in _in_betrieb(projekt):
        if zustand_jetzt(test) != Test.BESTANDEN:
            continue
        orte = {o.pk for o in test.arbeitsorte.all()}
        if orte and (ort is None or ort.pk not in orte):
            continue
        lauf = letzter_lauf(test)
        if lauf is None or lauf.ausgang != Testlauf.BESTANDEN or not lauf.stand.strip():
            continue
        eintraege.append(
            {
                "kennung": test.kennung,
                "stand": _bereinigt(lauf.stand),
                "pfadmuster": [_bereinigt(str(m)) for m in test.pfadmuster],
            }
        )
        if len(eintraege) == BESTANDEN_HOECHSTENS:
            break
    return eintraege


def fuer_auftragsliste(projekt: Projekt) -> dict:
    """In der Auftragsliste eines Projekts (``kipm_auftraege``): dieselbe Erinnerung wie beim
    Sitzungsstart, also die fehlgeschlagenen und die fälligen Tests mit Ausführung, oder dass die
    Testliste fehlt. Ohne Modulauswahl, weil die Liste alle Aufträge des Projekts zeigt. Ein Chat,
    der nur nachsieht und keinen Auftrag anlegt, läse sonst keinen Hinweis (KIPM-63). Speichert
    nichts."""
    erinnerung = fuer_sitzungsstart(projekt)
    del erinnerung["ausgeblendet"]
    return erinnerung


def fuer_planung(projekt: Projekt) -> dict:
    """Beim Anlegen und Planen eines Auftrags: die Testliste und die Frage, was er berührt."""
    tests = _in_betrieb(projekt)
    return _erinnerung(len(tests), _FRAGE, tests)


def fuer_auftrag(auftrag: Auftrag) -> dict:
    """Beim Übernehmen: die Tests, zu deren Teilen der Auftrag gehört. Pfadmuster sind vor der
    Arbeit nicht prüfbar und gelten als passend."""
    tests = _in_betrieb(auftrag.projekt)
    module = _modul_mit_eltern(auftrag.modul)
    arbeitsort = auftrag.aktuelle_revision.arbeitsort_id
    passend = [t for t in tests if _passt(t, module, arbeitsort, None)]
    return _erinnerung(len(tests), _ZUM_AUFTRAG if passend else _KEIN_TEST, passend)


def fuer_ergebnis(akteur: Akteur, auftrag: Auftrag, ergebnis: Ergebnis) -> dict:
    """Nach dem Einreichen des Ergebnisses: die fälligen Tests, die der erledigte Auftrag berührt,
    mit Ausführung. Dazu zählt auch ein Test, der schon seit einem früheren Auftrag fällig ist
    (gebündelt): Er läuft jetzt einmal auf dem neuesten Stand. Blockiert das Ergebnis den
    Auftrag, steht nichts an."""
    tests = _in_betrieb(auftrag.projekt)
    faellig = []
    if auftrag.zustand == Auftrag.ERLEDIGT:
        beruehrt, _ = _beruehrt(akteur, auftrag, ergebnis, tests)
        faellig = [t for t in beruehrt if zustand_jetzt(t) == Test.FAELLIG]
    return _erinnerung(len(tests), _JETZT if faellig else "", faellig, mit_ausfuehrung=True)


def fuer_aenderung(projekt: Projekt, dateien, stand) -> dict:
    """Nach einer gemeldeten Änderung ohne Auftrag (``aenderung_melden``): die fälligen Tests, die
    sie berührt, mit Ausführung; auch ein Test, der schon vorher fällig war. Speichert nichts."""
    tests = _in_betrieb(projekt)
    pfade, stand = _aenderung_angaben(dateien, stand)
    beruehrt = _von_aenderung_beruehrt(tests, pfade, stand)
    faellig = [t for t in beruehrt if zustand_jetzt(t) == Test.FAELLIG]
    return _erinnerung(
        len(tests), _NACH_AENDERUNG if faellig else "", faellig, mit_ausfuehrung=True
    )


def hinweis_nach_lauf(test: Test, lauf: Testlauf) -> str | None:
    """Nach einem gemeldeten Ergebnis: bei „fehlgeschlagen“ die Aufforderung, Fred ein Issue
    vorzuschlagen (KI-PM legt keines an); und wenn während des Laufs eine Änderung kam, dass der
    Test wieder fällig ist. Sonst nichts. Der Lauf steht immer mit seiner Nummer da."""
    teile = []
    if lauf.ausgang == Testlauf.FEHLGESCHLAGEN:
        teile.append(
            f"{test.kennung} ist fehlgeschlagen (Lauf {lauf.pk}, Stand "
            f"{lauf.stand or 'ohne Angabe'}). Schlage Fred ein Issue dazu vor und lege es erst "
            "nach seinem Ja an (kipm_auftrag_anlegen mit art=issue); KI-PM legt keines an und "
            "ändert keinen Auftrag."
        )
    if lauf.ausgang != Testlauf.LAEUFT and test.zustand == Test.FAELLIG:
        teile.append(
            f"Während Lauf {lauf.pk} kam eine Änderung: {test.kennung} ist wieder fällig und "
            "läuft auf dem neuen Stand noch einmal."
        )
    return " ".join(teile) or None


# --- Überblick für Fred (KIPM-55) ---------------------------------------------------------------
# Was der Kasten „Tests“ im Fenster „Überblick“ zeigt, und der eine Schritt, den Fred dort tut.
# Die Seite stellt nur dar: Reihenfolge, Zustand und ob die Knöpfe erscheinen, steht hier.

LAEUFE_IM_UEBERBLICK = 5
# Was Fred braucht, steht oben.
_REIHENFOLGE = (Test.FEHLGESCHLAGEN, Test.FAELLIG, Test.LAEUFT, Test.NEU, Test.BESTANDEN)
_ZUSTAND_WORT = dict(Test.ZUSTAENDE)


def _von_hand_erlaubt(akteur: Akteur, projekt: Projekt) -> None:
    """Von Hand meldet ein Mensch, und zwar der Owner. Eine KI meldet Beginn und Ergebnis
    getrennt und mit Befehl und Stand."""
    _projekt_sichtbar(akteur, projekt)
    if not akteur.ist_mensch:
        raise KeinZugriff(
            "Von Hand meldet ein Mensch in der Oberfläche; eine KI meldet mit "
            "kipm_test_beginnen und kipm_test_ergebnis."
        )
    _owner_oder_chat(akteur, projekt, "Testläufe melden")


def _lauf_zeile(lauf: Testlauf, jetzt) -> dict:
    """Ein Lauf in der Anzeige, immer mit seiner Nummer."""
    return {
        "lauf": lauf.pk,
        "ausgang": lauf.ausgang,
        "ausgang_wort": lauf.get_ausgang_display(),
        "stand": lauf.stand,
        "befehl": lauf.befehl,
        "begonnen": lauf.begonnen_am,
        "beendet": lauf.beendet_am,
        "gemeldet_von": lauf.gemeldet_von,
        "ohne_ergebnis": _ohne_ergebnis(lauf, jetzt),
    }


def _gehoert_zu_text(test: Test) -> list[str]:
    """„Gehört zu“ in Worten; ohne Modul und Arbeitsort gilt der Test für das ganze Projekt."""
    teile = [f"Modul {m.name}" for m in sorted(test.module.all(), key=lambda m: m.kennung)]
    teile += [
        f"Arbeitsort {o.name}" for o in sorted(test.arbeitsorte.all(), key=lambda o: o.kennung)
    ]
    teile = teile or ["ganzes Projekt"]
    if test.pfadmuster:
        teile.append("Dateien " + ", ".join(str(m) for m in test.pfadmuster))
    return teile


def _seitenstand(test: Test, letzter: int | None, ausgang: str) -> str:
    return f"{test.revision}-{letzter or 0}-{ausgang}"


def seitenstand(test: Test) -> str:
    """Woran sich zeigt, ob eine geladene Seite noch gilt: die Revision (die Schritte) und der
    letzte Lauf mit seinem Ausgang. Fällig werden ändert die Revision nicht; darum gehört der Lauf
    dazu, sonst zählte ein Klick in einem alten Fenster, nachdem der Test gemeldet und neu fällig
    wurde. Der Ausgang gehört dazu, weil ein liegengebliebener Lauf sein Ergebnis auch spät noch
    bekommen kann: seine Nummer bleibt dabei gleich."""
    lauf = letzter_lauf(test)
    return _seitenstand(test, lauf.pk if lauf else None, lauf.ausgang if lauf else "")


def _aenderung(test: Test, zustand: str) -> dict | None:
    """Die Änderung, die den Test fällig macht. ``erst_nach_lauf``: sie kam während eines Laufs,
    fällig ist der Test erst mit dessen Ergebnis (``lauf_ergebnis``)."""
    if test.faellig_seit is None:
        return None
    return {
        "seit": test.faellig_seit,
        "grund": test.faellig_grund,
        "erst_nach_lauf": zustand != Test.FAELLIG,
    }


def _ueberblick_zeile(test: Test, zustand: str, gesperrt: str, jetzt) -> dict:
    """Eine Zeile des Kastens. ``melden`` steht nur bei einem fälligen Test von Hand: dann zeigt
    die Seite die zwei Knöpfe, mit ``gesperrt`` abgeschaltet und mit dem Grund; ``stand`` gibt sie
    beim Melden zurück (``seitenstand``)."""
    laeufe = [_lauf_zeile(x, jetzt) for x in test.laeufe.order_by("-id")[:LAEUFE_IM_UEBERBLICK]]
    von_hand = test.art == Test.VON_HAND
    letzter = laeufe[0] if laeufe else None
    stand = _seitenstand(
        test, letzter["lauf"] if letzter else None, letzter["ausgang"] if letzter else ""
    )
    return {
        "kennung": test.kennung,
        "nummer": test.nummer,
        "name": test.name,
        "beschreibung": test.beschreibung,
        "ausfuehrung": test.ausfuehrung,
        "art": test.get_art_display(),
        "von_hand": von_hand,
        "zustand": zustand,
        "zustand_wort": _ZUSTAND_WORT[zustand],
        "gehoert_zu": _gehoert_zu_text(test),
        "grund": test.grund,
        "aenderung": _aenderung(test, zustand),
        "letzter_lauf": letzter,
        "laeufe": laeufe,
        "weitere_laeufe": max(test.lauf_zahl - len(laeufe), 0),
        "melden": {"gesperrt": gesperrt, "stand": stand}
        if von_hand and zustand == Test.FAELLIG
        else None,
    }


def fuer_ueberblick(akteur: Akteur, projekt: Projekt) -> dict:
    """Der Kasten „Tests“ im Fenster „Überblick“: je Test eine Zeile mit dem Zustand für die
    Anzeige (``zustand_jetzt``) und den letzten Läufen. ``tests`` sind die Tests in Betrieb, was
    Fred braucht zuerst (fehlgeschlagen, fällig, läuft), dann nach Nummer; ``zaehlung`` nennt je
    Zustand die Anzahl in Worten; ``ausser_betrieb`` sind die nicht mehr gebrauchten. Speichert
    nichts."""
    _projekt_sichtbar(akteur, projekt)
    try:
        _von_hand_erlaubt(akteur, projekt)
        gesperrt = ""
    except KeinZugriff as fehler:
        gesperrt = str(fehler)
    jetzt = timezone.now()
    alle = (
        Test.objects.filter(projekt=projekt)
        .annotate(lauf_zahl=Count("laeufe"))
        .prefetch_related("module", "arbeitsorte")
    )
    zeilen = [_ueberblick_zeile(t, zustand_jetzt(t, jetzt), gesperrt, jetzt) for t in alle]
    in_betrieb = sorted(
        (z for z in zeilen if z["zustand"] != Test.NICHT_MEHR_GEBRAUCHT),
        key=lambda z: (_REIHENFOLGE.index(z["zustand"]), z["nummer"]),
    )
    zahl = {z: sum(1 for x in in_betrieb if x["zustand"] == z) for z in _REIHENFOLGE}
    return {
        "tests": in_betrieb,
        "ausser_betrieb": [z for z in zeilen if z["zustand"] == Test.NICHT_MEHR_GEBRAUCHT],
        "zaehlung": [(_ZUSTAND_WORT[z], zahl[z]) for z in _REIHENFOLGE if zahl[z]],
    }


def von_hand_melden(akteur: Akteur, test: Test, *, ausgang: str, gelesen) -> Testlauf:
    """Fred meldet im Überblick einen Test von Hand: Beginn und Ergebnis in einem Schritt, alles
    oder nichts. Geht nur, solange der Test für die Anzeige fällig ist (``zustand_jetzt``), also
    genau dann, wenn die Seite die Knöpfe zeigt; ein zweiter Klick meldet nicht noch einmal.
    ``gelesen`` ist der Stand, mit dem die Seite den Test gezeigt hat (``seitenstand``): wurden
    die Schritte inzwischen geändert oder wurde ein Lauf gemeldet, zählt der Klick nicht."""
    _von_hand_erlaubt(akteur, test.projekt)
    with transaction.atomic():
        test = Test.objects.select_related("projekt").get(pk=test.pk)
        if test.art != Test.VON_HAND:
            raise Konflikt(
                f"{test.kennung} ist kein Test von Hand; ihn führt die KI aus und meldet ihn."
            )
        zustand = zustand_jetzt(test)
        if zustand != Test.FAELLIG:
            raise Konflikt(
                f"{test.kennung} ist nicht fällig (jetzt: {_ZUSTAND_WORT[zustand]}); zu melden "
                "ist nichts."
            )
        if str(gelesen or "").strip() != seitenstand(test):
            raise Konflikt(
                f"{test.kennung}: Die Seite ist veraltet (die Schritte wurden geändert oder ein "
                "Lauf wurde gemeldet). Bitte die Schritte neu lesen und dann melden."
            )
        lauf = lauf_beginnen(akteur, test)
        return lauf_ergebnis(akteur, test, lauf=lauf, ausgang=ausgang)


# --- Tafel und „Wartet auf dich“ (KIPM-56) -------------------------------------------------------
# Welche Tests auf der Auftragstafel stehen und welche auf Fred warten. Die Seiten stellen nur dar.

# Die Sonderspalte „Tests“ zeigt nur, was Aufmerksamkeit braucht; das Dringende steht oben.
_AUF_DER_TAFEL = (Test.FEHLGESCHLAGEN, Test.FAELLIG, Test.LAEUFT)


def _karte(test: Test, zustand: str, jetzt) -> dict:
    """Ein Test als Karte oder Eintrag: Zustand als Wort und der letzte Lauf mit Nummer."""
    lauf = letzter_lauf(test)
    return {
        "kennung": test.kennung,
        "nummer": test.nummer,
        "name": test.name,
        "zustand": zustand,
        "zustand_wort": _ZUSTAND_WORT[zustand],
        "von_hand": test.art == Test.VON_HAND,
        "gehoert_zu": _gehoert_zu_text(test),
        "letzter_lauf": _lauf_zeile(lauf, jetzt) if lauf else None,
    }


def fuer_tafel(
    projekt: Projekt, *, modul: Modul | None = None, ohne_modul: bool = False
) -> list[dict] | None:
    """Die Sonderspalte „Tests“ der Auftragstafel: die Tests in Betrieb, die für die Anzeige
    (``zustand_jetzt``) fehlgeschlagen, fällig oder am Laufen sind, in dieser Reihenfolge und
    darin nach Nummer. Bestandene und neue Tests stehen nur im Überblick. ``None``: Das Projekt
    hat keine Testliste, die Spalte entfällt; eine leere Liste heißt, dass nichts ansteht. Die
    Modulauswahl der Tafel gilt wie bei den Aufträgen: ``modul`` umfasst seine Untermodule,
    ``ohne_modul`` heißt nur Tests ohne Modul (auch ohne Modul eines Arbeitsorts). Speichert
    nichts."""
    tests = _in_betrieb(projekt)
    if not tests:
        return None
    jetzt = timezone.now()
    familie = set(modul_teilbaum(modul)) if modul is not None else None
    karten = []
    for test in tests:
        zustand = zustand_jetzt(test, jetzt)
        if zustand not in _AUF_DER_TAFEL:
            continue
        module = _zugeordnete_module(test)
        if (familie is not None and not module & familie) or (ohne_modul and module):
            continue
        karten.append(_karte(test, zustand, jetzt))
    return sorted(karten, key=lambda k: (_AUF_DER_TAFEL.index(k["zustand"]), k["nummer"]))


def wartet_auf_dich(projekt: Projekt) -> list[dict]:
    """Was von der Testliste auf Fred wartet: fehlgeschlagene Tests (dazu gehört ein Issue) und
    fällige Tests von Hand (die meldet nur er). Ein fälliger automatischer Test wartet auf die
    KI, nicht auf Fred. Maßgeblich ist ``zustand_jetzt``. ``seit``: das Ende des fehlgeschlagenen
    Laufs, sonst seit wann der Test fällig ist (bei einem liegengebliebenen Lauf dessen Beginn).
    Fehlgeschlagene zuerst, darin nach Nummer. Speichert nichts."""
    jetzt = timezone.now()
    wartet = []
    for test in _in_betrieb(projekt):
        zustand = zustand_jetzt(test, jetzt)
        kaputt = zustand == Test.FEHLGESCHLAGEN
        if not kaputt and not (zustand == Test.FAELLIG and test.art == Test.VON_HAND):
            continue
        karte = _karte(test, zustand, jetzt)
        lauf = karte["letzter_lauf"] or {}
        seit = lauf.get("beendet") if kaputt else test.faellig_seit or lauf.get("begonnen")
        wartet.append(karte | {"seit": seit})
    return sorted(wartet, key=lambda w: (w["zustand"] != Test.FEHLGESCHLAGEN, w["nummer"]))
