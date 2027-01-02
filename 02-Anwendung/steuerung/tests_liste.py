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

Testläufe (KIPM-52): Wer einen Test am PC ausführt, meldet den Beginn (``lauf_beginnen``, Zustand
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

Ort und Testserver (KIPM-70, KIPM-72): Ein automatischer Test läuft auf dem Testserver, auch ohne
Angabe (``ort_jetzt``); „beides“ und „PC“ (nur mit Grund) stehen ausdrücklich da. Die KI startet ihn
mit dem Aufruf, den KI-PM nennt (``aufruf``), und meldet nichts: KI-PM holt Beginn und Ergebnis beim
Testserver ab (``testdienst.py`` ruft ``serverlauf_melden`` und ``serverlaeufe_abgleichen``). Einen
Beginn mit ``laufkennung`` zu melden geht weiter; ohne sie wird er abgelehnt, damit nichts still am
PC läuft. Auf dem Testserver läuft nur, was hier angelegt ist: Der Startbefehl liest diese Liste und
lehnt alles andere ab. KI-PM legt selbst keine Tests an; ein Lauf ohne Testnummer (aus der Zeit
davor) wird nicht eingetragen. ``ERKANNT`` als Ausführung meint alle Tests, die der Testserver in
einem Ordner findet, darum immer mit genau einem Arbeitsort.
Der letzte Lauf ist der zuletzt begonnene (``letzter_lauf``); er bestimmt den Zustand, ein älterer
steht nur im Verlauf. Nur „bestanden“ mit Rückgabewert 0 ist bestanden, und nur für Änderungen vor
dem Start des Laufs (``geaendert_am``); sonst bleibt der Test fällig. Ein Serverlauf wird nicht
durch Zeit fällig, sondern erst, wenn der Testdienst antwortet und ihn nicht kennt
(``Testlauf.dienst_fehlt_seit``). KI-PM startet weiterhin nichts.

Anlegen ohne einzelnes Ja (KIPM-72): Hat das Projekt einen freigegebenen oder laufenden Auftrag,
trägt er einen neuen Test für den Testserver (``auftrag_fuer_neuen_test``). Was Fred Arbeit macht
(von Hand) oder am PC läuft, braucht weiter sein Ja, ebenso jede Änderung.

Dieses Modul ist die einzige Stelle für die Regeln der Testliste.
"""

import re
from collections.abc import Iterable
from datetime import timedelta
from pathlib import PurePosixPath

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Max
from django.utils import timezone

from .akte import (
    _SCHLUESSELENDE,
    _bereinigt,
    _erwartet,
    _gleiches_projekt,
    _owner_oder_chat,
    _version,
)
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
    Ereignis,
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
# So viel vom Ende wird auf Schlüssel durchsucht: Auch der Anfang eines langen liegt noch darin.
# Befehl und Stand werden auf diese Länge gekürzt, vom Anfang her.
AUSGABE_LESEN = 4 * AUSGABE_LAENGE
# Ändert ein Auftrag nur solche Dateien, wird durch ihn kein Test fällig.
DOKUMENTE = (".md", ".txt")
_GEHOERT_ZU = ("module", "arbeitsorte", "pfadmuster")
# Ausführung für alle Tests, die der Testserver im Ordner findet; ebenso in pc/testdienst.py.
ERKANNT = "automatisch erkannt"
_UNGESICHERT = " mit Änderungen ohne Commit"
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
        "ort": test.ort,
        "ort_grund": test.ort_grund,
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
    return ERKANNT if " ".join(text.split()).casefold() == ERKANNT else text


def _art(wert) -> str:
    if wert not in dict(Test.ARTEN):
        raise DienstFehler("Unbekannte Art: erlaubt sind „automatisch“ und „hand“ (von Hand).")
    return wert


def _ort(ort, grund, art: str) -> tuple[str, str]:
    """Ort und Grund zusammen, weil sie nur zusammen gelten: „PC“ verlangt einen Grund, jeder
    andere Ort hat keinen. Leer bleibt erlaubt (``ort_jetzt``)."""
    grund = str(grund or "").strip()
    if ort not in ("", *dict(Test.ORTE)):
        raise DienstFehler(
            "Unbekannter Ort: erlaubt sind „server“ (Testserver), „pc“ (nur mit ort_grund) und "
            "„beides“."
        )
    if art == Test.VON_HAND and ort in (Test.SERVER, Test.BEIDES):
        raise DienstFehler("Ein Test von Hand läuft nicht auf dem Testserver; ihn führt Fred aus.")
    if ort != Test.PC:
        if grund:
            raise DienstFehler("ort_grund gehört nur zum Ort „pc“: warum er dort laufen muss.")
        return ort, ""
    if not grund:
        raise DienstFehler(
            "Der Grund fehlt (ort_grund): Warum läuft der Test nur am PC, zum Beispiel weil er "
            "Windows oder angeschlossene Hardware braucht? Sonst gehört er auf den Testserver."
        )
    if len(grund) > Test._meta.get_field("ort_grund").max_length:
        raise DienstFehler("Der Grund für den PC ist zu lang (höchstens 300 Zeichen).")
    return ort, grund


def ort_jetzt(test: Test) -> str:
    """Wo der Test läuft: ohne Angabe auf dem Testserver; leer bei einem Test von Hand, denn den
    führt Fred aus."""
    return test.ort or ("" if test.art == Test.VON_HAND else Test.SERVER)


def _auf_dem_server(test: Test) -> bool:
    return ort_jetzt(test) in (Test.SERVER, Test.BEIDES)


def aufruf(test: Test) -> str:
    """Was ein Chat im Projektordner ausführt: bei einem Server-Test der Start über den Testdienst,
    nie der PC-Befehl; bei „beides“ stehen beide da."""
    if not _auf_dem_server(test):
        return test.ausfuehrung
    start = f"{settings.KIPM_TESTDIENST_AUFRUF} testen {test.kennung}"
    return start if test.ort != Test.BEIDES else f"{start} (oder am PC: {test.ausfuehrung})"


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


def _ein_ordner(ausfuehrung: str, orte) -> None:
    """„Alle Tests“ meint die Tests eines Ordners. Stünde der Test für mehrere, überdeckte das
    Ergebnis des einen das des anderen."""
    if ausfuehrung == ERKANNT and len(orte) != 1:
        raise DienstFehler(
            f"„{ERKANNT}“ meint alle Tests eines Ordners: Nenne genau einen Arbeitsort."
        )


def _nicht_ausser_betrieb(test: Test) -> None:
    if test.zustand == Test.NICHT_MEHR_GEBRAUCHT:
        raise Konflikt(
            f"{test.kennung} wird nicht mehr gebraucht und bleibt unverändert. "
            "Für einen neuen Bedarf einen neuen Test anlegen."
        )


# --- Fällig werden ------------------------------------------------------------------------------

_FAELLIG_FELDER = ["zustand", "faellig_seit", "faellig_grund", "geaendert_am"]


def _faellig_merken(test: Test, grund: str, *, geaendert: bool = True) -> bool:
    """Setzt die Felder, ohne zu speichern. ``False``: nichts zu tun, weil der Test außer Betrieb
    ist oder die Fälligkeit schon ansteht (bündeln); ``geaendert_am`` rückt auch dann nach, außer
    es hat sich nichts geändert, was der Test prüft (neuer Ort, falsch gemeldeter Lauf)."""
    if test.zustand == Test.NICHT_MEHR_GEBRAUCHT:
        return False
    if geaendert:
        test.geaendert_am = timezone.now()
    elif test.geaendert_am is None:  # vor KIPM-70 angelegt
        test.geaendert_am = test.faellig_seit or test.angelegt_am
    if test.zustand == Test.FAELLIG:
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


def hat_servertests(projekt: Projekt) -> bool:
    return any(_auf_dem_server(t) for t in _in_betrieb(projekt))


def _nur_dokumente(dateien: list[str]) -> bool:
    """Keine lesbare Datei in der Meldung heißt nicht prüfbar, nicht „nur Dokumente“."""
    return bool(dateien) and all(d.casefold().endswith(DOKUMENTE) for d in dateien)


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
    dateien = None if von_werkbank else (_geaenderte_dateien(ergebnis) or None)
    if _nur_dokumente(dateien or []):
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
            test.save(update_fields=["geaendert_am"])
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
    """Der letzte Lauf hat ein Ergebnis und lief schon auf dem gemeldeten Stand. Mit Änderungen
    ohne Commit lief er auf etwas anderem."""
    lauf = letzter_lauf(test)
    return (
        lauf is not None
        and lauf.ausgang != Testlauf.LAEUFT
        and not lauf.ungesichert
        and _gleicher_stand(lauf.stand, stand)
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


def auftrag_fuer_neuen_test(projekt: Projekt, angaben: dict) -> Auftrag | None:
    """Der Auftrag, mit dem eine KI diesen Test ohne Freds einzelnes Ja anlegen darf: freigegeben
    oder in Arbeit, im selben Projekt. ``None``: Sie muss ihn fragen, auch bei einem Test von Hand
    oder einem, der am PC laufen soll."""
    nur_server = (angaben.get("ort") or "") in ("", Test.SERVER)
    if (angaben.get("art") or Test.AUTOMATISCH) != Test.AUTOMATISCH or not nur_server:
        return None
    offen = Auftrag.objects.filter(
        projekt=projekt, zustand__in=(Auftrag.IN_ARBEIT, Auftrag.FREIGEGEBEN)
    )
    return offen.order_by("-zustand", "-aktualisiert_am").first()  # IN_ARBEIT vor FREIGEGEBEN


def anlegen(akteur: Akteur, projekt: Projekt, *, auftrag: Auftrag | None = None, **angaben) -> Test:
    """Der Chat des Projekts nach Freds Ja oder mit einem ``auftrag`` (``auftrag_fuer_neuen_test``),
    der dann im Verlauf steht; oder Fred von Hand. Die ``angaben`` nennt ``_anlegen``."""
    _owner_oder_chat(akteur, projekt, "Tests anlegen")
    return _anlegen(akteur, projekt, zusatz=f", zu {auftrag.nummer}" if auftrag else "", **angaben)


def _anlegen(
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
    ort: str = "",
    ort_grund: str = "",
    zusatz: str = "",
) -> Test:
    name, ausfuehrung, art = _name(name), _ausfuehrung(ausfuehrung), _art(art)
    muster = _pfadmuster(pfadmuster)
    ort, ort_grund = _ort(ort, ort_grund, art)
    with transaction.atomic():
        zu_modulen = _gehoert_zu(projekt, Modul, module)
        zu_orten = _gehoert_zu(projekt, Arbeitsort, arbeitsorte)
        _ein_ordner(ausfuehrung, zu_orten)
        nummer = (Test.objects.filter(projekt=projekt).aggregate(m=Max("nummer"))["m"] or 0) + 1
        test = Test(
            projekt=projekt,
            nummer=nummer,
            name=name,
            beschreibung=str(beschreibung or "").strip(),
            ausfuehrung=ausfuehrung,
            art=art,
            pfadmuster=muster,
            ort=ort,
            ort_grund=ort_grund,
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
            anlass=test.name + zusatz,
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
    ort: str | None = None,
    ort_grund: str | None = None,
) -> Test:
    """Nur Angegebenes ändert sich; eine leere Liste bei „gehört zu“ entfernt die Zuordnung. Ein
    neuer Ort macht den Test fällig, wenn sein letzter Lauf dort nicht zählt."""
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
        neuer_ort = test.ort if ort is None else ort
        # Der bisherige Grund gilt nur weiter, solange der Test am PC bleibt.
        bisher = test.ort_grund if neuer_ort == Test.PC else ""
        test.ort, test.ort_grund = _ort(
            neuer_ort, bisher if ort_grund is None else ort_grund, test.art
        )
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
        _ein_ordner(test.ausfuehrung, test.arbeitsorte.all() if zu_orten is None else zu_orten)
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
            # Was Fred ansah, hat der Testserver nicht geprüft.
            "Art" if nachher["art"] == Test.AUTOMATISCH != vorher["art"] else "",
            "Ort" if test.ort != vorher["ort"] and _lief_woanders(test) else "",
        ]
        if any(gruende):
            grund = " und ".join(g for g in gruende if g) + " geändert"
            _faellig_merken(test, grund, geaendert=any(gruende[:3]))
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


_BEGONNEN = "Testlauf begonnen"


_FALSCH_GEMELDET = " (falsch gemeldet bei "


def letzter_lauf(test: Test) -> Testlauf | None:
    """Der zuletzt begonnene Lauf, nicht der zuletzt eingetragene: Vom Testserver kommen Läufe auch
    verspätet. Unter einer falsch gemeldeten Laufkennung lief der Test nicht."""
    return test.laeufe.exclude(laufkennung__contains=_FALSCH_GEMELDET).first()


def _lief_woanders(test: Test) -> bool:
    """Der letzte Lauf war nicht dort, wo der Test jetzt läuft; bei „beides“ zählt jeder."""
    lauf, ort = letzter_lauf(test), ort_jetzt(test)
    return lauf is not None and ort in (Test.SERVER, Test.PC) and lauf.ort != ort


def _ohne_ergebnis(lauf: Testlauf | None, jetzt=None) -> bool:
    """Es kommt kein Ergebnis mehr: Der Lauf ist seit ``STILL_STUNDEN`` gemeldet, oder der
    Testdienst kennt ihn nicht. Bei einem Lauf auf dem Testserver zählt die Zeit nicht."""
    if lauf is None or lauf.ausgang != Testlauf.LAEUFT:
        return False
    if lauf.laufkennung:
        return lauf.dienst_fehlt_seit is not None
    return (jetzt or timezone.now()) - lauf.begonnen_am >= timedelta(hours=STILL_STUNDEN)


def zustand_jetzt(test: Test, jetzt=None) -> str:
    """Der Zustand für die Anzeige: „läuft“ ohne Ergebnis nach ``STILL_STUNDEN`` gilt wieder als
    fällig. Gespeichert wird dabei nichts."""
    if test.zustand == Test.LAEUFT and _ohne_ergebnis(letzter_lauf(test), jetzt):
        return Test.FAELLIG
    return test.zustand


def _laufkennung(test: Test, wert) -> str:
    """Die Kennung, die der Testdienst beim Start ausgibt, oder leer für einen Lauf am PC. Passt
    beides nicht zum Ort des Tests, nennt die Ablehnung den richtigen Aufruf."""
    kennung = str(wert or "").strip()
    if not kennung:
        if ort_jetzt(test) == Test.SERVER:
            raise DienstFehler(
                f"{test.kennung} läuft auf dem Testserver. Im Projektordner starten: "
                f"{aufruf(test)} – zu melden ist nichts, KI-PM holt das Ergebnis ab. Ist der "
                "Testserver nicht erreichbar, sag es Fred; weiche nicht auf den PC aus. Geht der "
                "Test nur am PC (Windows, angeschlossenes Gerät, Emulator), schlage Fred ort=pc "
                "mit ort_grund vor (kipm_test_aendern)."
            )
        return ""
    if test.art == Test.VON_HAND:
        raise DienstFehler(
            f"{test.kennung} ist ein Test von Hand; ihn führt Fred aus, nicht der Testserver."
        )
    if test.ort == Test.PC:
        raise DienstFehler(
            f"{test.kennung} läuft nur am PC ({test.ort_grund}); eine Laufkennung gibt es dort "
            "nicht. Soll er auf den Testserver, zuerst mit kipm_test_aendern den Ort ändern."
        )
    if not re.fullmatch(re.escape(test.projekt.kennung) + r"-[0-9]{8}-[0-9]{6}", kennung):
        raise DienstFehler(
            "Die Laufkennung passt nicht zu diesem Projekt. Gemeint ist die Kennung, die der "
            f"Testdienst beim Start ausgibt, etwa {test.projekt.kennung}-20270104-101500."
        )
    return kennung


def _laeuft_schon(test: Test, offen: Testlauf) -> str:
    seit = f"{timezone.localtime(offen.begonnen_am):%d.%m.%Y %H:%M}"
    kopf = f"{test.kennung} läuft schon (seit {seit}, gemeldet von {offen.gemeldet_von}). "
    if offen.laufkennung:
        return kopf + (
            f"Das Ergebnis von {offen.laufkennung} holt KI-PM selbst beim Testserver ab; danach "
            "darf ein neuer Lauf beginnen."
        )
    return kopf + (
        f"Erst das Ergebnis melden; nach {STILL_STUNDEN} Stunden ohne Ergebnis darf ein neuer "
        "Lauf beginnen."
    )


def lauf_beginnen(akteur: Akteur, test: Test, *, laufkennung: str | None = None) -> Testlauf:
    """Den Beginn eines Laufs melden: der Chat des Projekts oder der Owner. Geht aus jedem
    Zustand außer „nicht mehr gebraucht“; läuft schon einer, erst nach ``STILL_STUNDEN`` ohne
    Ergebnis. Der Lauf nimmt die Fälligkeit auf: ``faellig_seit`` und ``faellig_grund`` sind
    danach leer, bis eine neue Änderung kommt.

    Ein Server-Test verlangt die ``laufkennung`` des Testdienstes. Ist der Lauf damit schon
    eingetragen (KI-PM hat ihn vor der Meldung selbst gefunden), kommt derselbe zurück. Eine neue
    Laufkennung geht auch, solange das Ergebnis der vorigen noch abzuholen ist: Auf dem Testserver
    läuft immer nur ein Test, also ist der vorige zu Ende; sein Ergebnis kommt noch an ihn."""
    _owner_oder_chat(akteur, test.projekt, "Testläufe melden")
    with transaction.atomic():
        test = Test.objects.select_related("projekt").get(pk=test.pk)
        _nicht_ausser_betrieb(test)
        kennung = _laufkennung(test, laufkennung)
        if kennung:
            schon = Testlauf.objects.select_related("test").filter(laufkennung=kennung).first()
            if schon is not None and schon.test_id != test.pk:
                raise Konflikt(f"Die Laufkennung gehört zu {schon.test.kennung}.")
            if schon is not None:
                return schon
            falsch = test.laeufe.filter(laufkennung=_falsche_kennung(test, kennung)).first()
            if falsch is not None:
                raise Konflikt(f"{falsch.grund}. Den Beginn dort melden.")
        offen = letzter_lauf(test)
        abgeloest = ""
        if test.zustand == Test.LAEUFT and offen is not None and offen.ausgang == Testlauf.LAEUFT:
            if _ohne_ergebnis(offen):
                abgeloest = f"; der Lauf von {offen.gemeldet_von} blieb ohne Ergebnis"
            elif kennung and offen.laufkennung:
                abgeloest = f"; das Ergebnis von {offen.laufkennung} steht noch aus"
            else:
                raise Konflikt(_laeuft_schon(test, offen))
        return _lauf_anlegen(akteur, test, kennung, abgeloest)


def _falsche_kennung(test: Test, kennung: str) -> str:
    return f"{kennung}{_FALSCH_GEMELDET}{test.kennung})"


def _lauf_anlegen(
    akteur: Akteur, test: Test, laufkennung: str, zusatz: str = "", *, beginn=None
) -> Testlauf:
    """Der Eintrag zum Beginn; in der Transaktion des Aufrufers, der alles geprüft hat. Mit
    ``beginn`` (nachgetragen) ändert er den Test nur, wenn kein später begonnener Lauf da ist und
    der Test noch in Betrieb ist."""
    lauf = Testlauf.objects.create(
        test=test,
        gemeldet_von=akteur.name,
        benutzer=akteur.benutzer,
        bindung=akteur.bindung,
        laufkennung=laufkennung,
    )
    if beginn is not None:
        lauf.begonnen_am = beginn
        lauf.save(update_fields=["begonnen_am"])
    if test.zustand != Test.NICHT_MEHR_GEBRAUCHT and letzter_lauf(test) == lauf:
        test.zustand = Test.LAEUFT
        test.geaendert_am = test.geaendert_am or test.faellig_seit
        test.faellig_seit, test.faellig_grund = None, ""
        test.save(update_fields=_FAELLIG_FELDER)
    version = _version(akteur, test.projekt, "Test", test, als_daten(test))
    auf_server = f" (Testserver, {laufkennung})" if laufkennung else ""
    _ereignis(
        akteur,
        projekt=test.projekt,
        objekt_typ="Test",
        objekt_kennung=test.kennung,
        ereignis=_BEGONNEN,
        anlass=test.name + auf_server + zusatz,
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
        if offen is not None and offen.laufkennung and offen.ausgang == Testlauf.LAEUFT:
            raise Konflikt(
                f"Das Ergebnis von {offen.laufkennung} holt KI-PM selbst beim Testserver ab; "
                "gemeldet wird es nicht. Den Stand zeigt kipm_tests."
            )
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
        befehl = ohne_schluessel(str(befehl or "")[:AUSGABE_LESEN]).strip()
        stand = ohne_schluessel(str(stand or "")[:AUSGABE_LESEN]).strip()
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
        ende = str(ausgabe or "")[-AUSGABE_LESEN:]
        offen.ausgabe = ohne_schluessel(ende).strip()[-AUSGABE_LAENGE:]
        offen.beendet_am = timezone.now()
        offen.gemeldet_von, offen.benutzer, offen.bindung = (
            akteur.name,
            akteur.benutzer,
            akteur.bindung,
        )
        offen.save()
        _ergebnis_wirken(akteur, test, offen)
    return offen


def _nach_dem_letzten_lauf(test: Test, gemeldet: Testlauf) -> bool:
    """Den Zustand bestimmt der zuletzt begonnene Lauf, sobald er fertig ist, gleich in welcher
    Reihenfolge Beginn und Ergebnis der Läufe eintreffen. ``True``: der Test ist wieder fällig."""
    if test.zustand != Test.LAEUFT:
        return False
    letzter = letzter_lauf(test)
    if letzter is not None and gemeldet.laufkennung and test.faellig_seit is None:
        # Der Beginn dieses Serverlaufs hat die Fälligkeit geleert. Entscheidet nun doch ein
        # anderer Lauf, gilt wieder, was der nicht geprüft hat.
        _aenderung_nach_start(test, letzter)
        if test.faellig_seit is None and _lief_woanders(test):
            test.faellig_seit, test.faellig_grund = timezone.now(), "Ort geändert"
    if letzter is not None and letzter.ausgang == Testlauf.LAEUFT:
        pass
    elif letzter is None or test.faellig_seit is not None:
        test.zustand = Test.FAELLIG
    elif letzter.ausgang == Testlauf.BESTANDEN:
        test.zustand = Test.BESTANDEN
    else:
        test.zustand = Test.FEHLGESCHLAGEN
    test.save(update_fields=_FAELLIG_FELDER)
    return test.zustand == Test.FAELLIG


def _ergebnis_wirken(akteur: Akteur, test: Test, lauf: Testlauf) -> None:
    """Was ein eingetragenes Ergebnis am Test ändert, dazu Version und Ereignis; in der
    Transaktion des Aufrufers."""
    bestanden = lauf.ausgang == Testlauf.BESTANDEN
    ereignis = "Test bestanden" if bestanden else "Test fehlgeschlagen"
    if _nach_dem_letzten_lauf(test, lauf):
        ereignis += ", wieder fällig"
    version = _version(akteur, test.projekt, "Test", test, als_daten(test))
    stand = (lauf.stand or "ohne Angabe") + (_UNGESICHERT if lauf.ungesichert else "")
    _ereignis(
        akteur,
        projekt=test.projekt,
        objekt_typ="Test",
        objekt_kennung=test.kennung,
        ereignis=ereignis,
        anlass=f"Stand {stand}: {lauf.befehl}"[:200],
        revision=str(test.revision),
        version=version,
    )


# --- Läufe auf dem Testserver (KIPM-70) -----------------------------------------------------------
# Aufgerufen nur von ``testdienst.py`` mit dem, was KI-PM beim Testserver abgeholt hat. Kein Chat
# und kein Mensch meldet hier; darum steht als Akteur der Testdienst im Verlauf.

TESTDIENST = "Testdienst"
UEBERSPRUNGEN_HOECHSTENS = 50
# Mehr nicht gemeldete Läufe je Projekt trägt KI-PM an einem Tag nicht nach.
NACHTRAGEN_JE_TAG = 100
_SCHLUESSELANFANG = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
# Eine Zeile nur aus Schlüsselzeichen. Davor und dahinter darf stehen, was pytest und unittest
# dazusetzen: Zeichen am Rand, Anführungszeichen, angezeigte Zeilenenden, „...“ für Gekürztes. Die
# Wiederholungen geben nichts zurück (``*+``): Sonst kostet viel Leerraum quadratisch viel Zeit.
_SCHLUESSELZEILE = re.compile(
    r"[ \t]*+(?:[E>|+-](?:[ \t]++|\Z))*+"
    r"(?:\?[ \t^+-]*+|(?:b?+[\"'])?+(?:(?:Proc-Type|DEK-Info):.*+"
    r"|(?:[\w+/=]|\\[rn])*+(?:[\"'][)\]},]*+)?+(?:(?<=[\w+/=\"'])\.{3})?+[ \t\r]*+))"
)
_SCHLUESSELSTUECK = re.compile(r"([A-Za-z0-9+/=]{40,}+)(?:\\[rn][A-Za-z0-9+/=]*+)*+")
_AUSGANG_GRUND = {
    "abgebrochen": "Der Lauf wurde abgebrochen",
    "zeitgrenze": "Zeitgrenze erreicht",
    "speichergrenze": "Speichergrenze erreicht",
    "platzgrenze": "Platzgrenze erreicht",
    "dienstfehler": "Fehler im Testdienst, nicht im Test",
}


def _schluesselstuecke(zeile: str) -> list[re.Match]:
    """Lange Stücke mit großen und kleinen Buchstaben und Ziffern. Hexadezimale Prüfsummen haben
    keine großen, Pfade meist viele Schrägstriche."""
    return [
        fund
        for fund in _SCHLUESSELSTUECK.finditer(zeile)
        if re.search("[A-Z]", fund[1])
        and re.search("[a-z]", fund[1])
        and re.search("[0-9]", fund[1])
        and fund[1].count("/") * 10 <= len(fund[1])
    ]


def _vorsatz_vor_schluessel(davor: str, zeile: str) -> str:
    """Protokolle setzen vor jede Zeile dasselbe, nur Zahlen wie die Uhrzeit ändern sich. Der
    Vorsatz dieser Zeile, wenn dahinter nur Schlüsseltext steht, sonst leer."""
    muster = r"[0-9]++".join(re.escape(teil) for teil in re.split(r"[0-9]+", davor))
    vorsatz = re.match(muster, zeile)
    if vorsatz and _SCHLUESSELZEILE.fullmatch(zeile, vorsatz.end()):
        return vorsatz[0]
    return ""


def ohne_schluessel(text: str) -> str:
    """``_bereinigt`` erkennt einen privaten Schlüssel nur ganz. Ein Auszug beginnt oder endet auch
    mittendrin: Dann fällt alles bis zu seinem Ende weg, oder ab seinem Anfang, was noch zu ihm
    gehört, auch wenn andere Zeilen dazwischenstehen. Was sonst in einer Zeile steht, bleibt: Es
    kann der Name eines roten Tests sein. Nicht erkannt wird ein Schlüssel ohne Anfang und Ende und
    eine kurze letzte Zeile hinter einer fremden."""
    entfernt = "[privater Schlüssel entfernt]"
    text = _bereinigt(text)
    if ende := max((e.end() for e in _SCHLUESSELENDE.finditer(text)), default=0):
        text = entfernt + text[ende:]
    zeilen, davor, begonnen, folgt = [], "", False, False
    for zeile in text.split("\n"):
        neu = zeile
        if anfang := _SCHLUESSELANFANG.search(zeile):
            neu = zeile[: anfang.start()] + entfernt
            davor, begonnen, folgt = zeile[: anfang.start()].rstrip(), True, True
        elif folgt and _SCHLUESSELZEILE.fullmatch(zeile):
            continue
        elif folgt and (vorsatz := _vorsatz_vor_schluessel(davor, zeile)):
            neu = f"{vorsatz} {entfernt}"
        elif begonnen and (stuecke := _schluesselstuecke(zeile)):
            for fund in reversed(stuecke):
                neu = neu[: fund.start()] + entfernt + neu[fund.end() :]
            davor, folgt = zeile[: stuecke[0].start()].rstrip(), True
        else:
            folgt = False
        if neu == zeile or not zeilen or neu != zeilen[-1]:  # derselbe Hinweis genügt einmal
            zeilen.append(neu)
    return "\n".join(zeilen)


def _grund_des_ausgangs(meldung: dict) -> str:
    """Warum der Lauf nicht bestanden ist, in Worten; leer heißt bestanden. Widersprechen sich
    Ausgang und Rückgabewert, zählt nie das Bessere."""
    ausgang, rueckgabe = meldung["ausgang"], meldung["rueckgabe"]
    if ausgang == Testlauf.BESTANDEN and rueckgabe == 0:
        return ""
    if ausgang == Testlauf.BESTANDEN:
        grund = f"Als bestanden gemeldet, aber mit Rückgabewert {rueckgabe}"
    elif ausgang == Testlauf.FEHLGESCHLAGEN:
        grund = f"Rückgabewert {rueckgabe}"
    else:
        grund = _AUSGANG_GRUND.get(ausgang, f"Unbekannter Ausgang „{ausgang}“")
    zusatz = str(meldung.get("grund") or "").strip()
    grund = ohne_schluessel(f"{grund}: {zusatz}" if zusatz else grund)
    return grund[: Testlauf._meta.get_field("grund").max_length]


def _gemeinter_test(projekt: Projekt, meldung: dict) -> Test | None:
    """Welcher Test lief. ``None``: keiner von hier, oder der Lauf nennt keine Testnummer."""
    nummer = _KENNUNG.fullmatch(meldung["test"])
    tests = Test.objects.select_related("projekt").filter(projekt=projekt)
    return tests.filter(nummer=int(nummer[1])).first() if nummer else None


def _nachtragen(akteur: Akteur, projekt: Projekt, test: Test | None, meldung: dict):
    """Ein Lauf, den noch niemand gemeldet hat. ``None``: Er gehört zu keinem Test, oder der Test
    läuft gerade noch am PC; dann kommt der Lauf beim nächsten Abholen dazu. Bei einem Test außer
    Betrieb steht er nur im Verlauf. Gehört er zu keinem Server-Test, oder sind es heute zu viele,
    sagt es ein ``DienstFehler``."""
    if not _KENNUNG.fullmatch(meldung["test"]):
        return None
    if test is None:
        raise DienstFehler(f"Den Test {meldung['test']} gibt es in {projekt.kennung} nicht.")
    if not _auf_dem_server(test) and test.zustand != Test.NICHT_MEHR_GEBRAUCHT:
        raise DienstFehler(f"{test.kennung} ist nicht für den Testserver vorgesehen.")
    if test.laeufe.filter(laufkennung=_falsche_kennung(test, meldung["kennung"])).exists():
        raise DienstFehler("Der Testserver nennt dafür wechselnde Tests.")
    letzter = letzter_lauf(test)
    if letzter is not None and letzter.ausgang == Testlauf.LAEUFT and not letzter.laufkennung:
        if not _ohne_ergebnis(letzter):
            return None
    nachgetragen = Ereignis.objects.filter(
        projekt=projekt,
        ereignis=_BEGONNEN,
        akteur_name=TESTDIENST,
        zeitpunkt__gte=timezone.now() - timedelta(days=1),
    )
    if nachgetragen.count() >= NACHTRAGEN_JE_TAG:
        raise DienstFehler(f"Für {projekt.kennung} wurden heute schon zu viele Läufe nachgetragen.")
    beginn = min(timezone.now(), meldung["beginn"])
    return _lauf_anlegen(akteur, test, meldung["kennung"], beginn=beginn)


def falsch_gemeldeten_schliessen(projekt: Projekt, meldung: dict) -> None:
    """Der Beginn wurde beim falschen Test gemeldet. Der Testdienst weiß, was lief: hier nichts.
    Der Eintrag endet mit dieser Auskunft und gibt die Laufkennung für den richtigen Test frei. Für
    den falschen gilt wieder sein voriger Lauf; ohne einen ist er fällig. Kommen mehrere Meldungen,
    geschieht das zuerst für alle: Zwei Kennungen können vertauscht sein."""
    akteur = Akteur(benutzer=None, bindung=None, name=TESTDIENST, ist_owner=False)
    with transaction.atomic():
        lauf = (
            Testlauf.objects.select_related("test__projekt")
            .filter(test__projekt=projekt, laufkennung=meldung["kennung"], ausgang=Testlauf.LAEUFT)
            .exclude(test=_gemeinter_test(projekt, meldung))
            .first()
        )
        if lauf is None:
            return
        test = lauf.test
        mit_nummer = _KENNUNG.fullmatch(meldung["test"])
        lief = meldung["test"] if mit_nummer else "eine Prüfung ohne Testnummer"
        lauf.grund = f"Unter dieser Laufkennung lief {lief}, nicht {test.kennung}"
        lauf.laufkennung = _falsche_kennung(test, lauf.laufkennung)
        lauf.ausgang, lauf.befehl, lauf.uebersprungen_zahl = (
            Testlauf.FEHLGESCHLAGEN,
            "nicht gelaufen",
            0,
        )
        lauf.beendet_am = lauf.abgeholt_am = timezone.now()
        lauf.save()
        if letzter_lauf(test) is None and _faellig_merken(test, lauf.grund, geaendert=False):
            test.save(update_fields=_FAELLIG_FELDER)
        _ergebnis_wirken(akteur, test, lauf)


def _aenderung_nach_start(test: Test, lauf: Testlauf) -> None:
    """Die letzte Änderung kam nach dem Start des Laufs. Wird ein Serverlauf erst danach gemeldet,
    hat das Beginnen ihre Fälligkeit geleert, obwohl kein Lauf sie geprüft hat: Sie gilt wieder.
    Der Testdienst nennt ganze Sekunden, daher der Abstand."""
    if (
        test.faellig_seit is None
        and test.geaendert_am is not None
        and test.geaendert_am >= lauf.begonnen_am + timedelta(seconds=1)
    ):
        test.faellig_seit = test.geaendert_am
        test.faellig_grund = "Änderung nach dem Start des letzten Laufs"


def serverlauf_melden(projekt: Projekt, meldung: dict) -> Testlauf | None:
    """Einen Lauf eintragen, wie ihn der Testdienst nennt: ``kennung, test, ausgang, rueckgabe,
    stand, ungesichert, befehl, beginn, ende, grund, ausgabe, hinweise, uebersprungen,
    uebersprungen_zahl``. Zurück kommt der Lauf, wenn sich etwas geändert hat. Ein eingetragenes
    Ergebnis bleibt, wie es ist. Lässt sich der Lauf keinem Server-Test zuordnen, sagt es ein
    ``DienstFehler``, außer er soll zu keinem gehören (``_nachtragen``)."""
    akteur = Akteur(benutzer=None, bindung=None, name=TESTDIENST, ist_owner=False)
    falsch_gemeldeten_schliessen(projekt, meldung)
    with transaction.atomic():
        gemeint = _gemeinter_test(projekt, meldung)
        lauf = (
            Testlauf.objects.select_related("test__projekt")
            .filter(test=gemeint, laufkennung=meldung["kennung"])
            .first()
        )
        if lauf is not None and lauf.ausgang != Testlauf.LAEUFT:
            return None
        neu = lauf is None
        if neu:
            lauf = _nachtragen(akteur, projekt, gemeint, meldung)
        if lauf is None:
            return None
        test = lauf.test
        # Gemeldet wird erst nach dem Start; den wirklichen Beginn kennt der Testdienst. Nach der
        # Meldung kann er nicht liegen, auch wenn dessen Uhr vorgeht.
        lauf.begonnen_am = min(lauf.begonnen_am, meldung["beginn"])
        lauf.stand = ohne_schluessel(str(meldung["stand"]))[:80]
        lauf.ungesichert = meldung["ungesichert"]
        if meldung["ausgang"] == Testlauf.LAEUFT:
            lauf.save(update_fields=["begonnen_am", "stand", "ungesichert"])
            _nach_dem_letzten_lauf(test, lauf)
            return lauf if neu else None
        lauf.grund = _grund_des_ausgangs(meldung)
        lauf.ausgang = Testlauf.FEHLGESCHLAGEN if lauf.grund else Testlauf.BESTANDEN
        lauf.rueckgabe = meldung["rueckgabe"]
        lauf.hinweise = [ohne_schluessel(h).strip() for h in meldung["hinweise"]]
        lauf.befehl = ohne_schluessel(str(meldung["befehl"]))
        lauf.ausgabe = ohne_schluessel(str(meldung["ausgabe"] or "")).strip()[-AUSGABE_LAENGE:]
        alle = [ohne_schluessel(str(u)).strip()[:300] for u in meldung["uebersprungen"]]
        lauf.uebersprungen = alle[:UEBERSPRUNGEN_HOECHSTENS]
        if len(alle) > UEBERSPRUNGEN_HOECHSTENS:
            lauf.uebersprungen.append(f"und {len(alle) - UEBERSPRUNGEN_HOECHSTENS} weitere")
        lauf.uebersprungen_zahl = meldung["uebersprungen_zahl"]
        lauf.beendet_am = meldung["ende"] or timezone.now()
        lauf.abgeholt_am, lauf.dienst_fehlt_seit = timezone.now(), None
        lauf.gemeldet_von = TESTDIENST
        lauf.save()
        _ergebnis_wirken(akteur, test, lauf)
    return lauf


def serverlaeufe_abgleichen(projekt: Projekt, bekannt: set[str], gelesen_am=None) -> None:
    """Der Testdienst hat geantwortet und kennt diese Läufe. Fehlt ein offener, kommt von ihm kein
    Ergebnis mehr; taucht er wieder auf, gilt er weiter. ``gelesen_am``: Was erst nach dem Abruf
    begann, kann in der Antwort nicht stehen."""
    jetzt = timezone.now()
    offene = Testlauf.objects.filter(
        test__projekt=projekt, ausgang=Testlauf.LAEUFT, begonnen_am__lt=gelesen_am or jetzt
    ).exclude(laufkennung="")
    for lauf in offene:
        if lauf.laufkennung in bekannt and lauf.dienst_fehlt_seit is not None:
            Testlauf.objects.filter(pk=lauf.pk).update(dienst_fehlt_seit=None)
        elif lauf.laufkennung not in bekannt and lauf.dienst_fehlt_seit is None:
            Testlauf.objects.filter(pk=lauf.pk).update(dienst_fehlt_seit=jetzt)


# --- Erinnerungen an die KI (KIPM-54) -----------------------------------------------------------
# Was KI-PM in den Antworten mitgibt, die eine KI ohnehin liest. Gelesen wird nur; wer fragen
# darf, hat die Schnittstelle schon geprüft. Texte der Liste sind Projektdaten: ohne Geheimnisse.

ERINNERN_HOECHSTENS = 20
OHNE_LISTE = (
    "Dieses Projekt hat noch keine Testliste. Auf dem Testserver läuft nur, was hier angelegt ist. "
    "Willst du testen: zuerst kipm_test_anlegen, mit dem Befehl als ausfuehrung oder mit "
    f"„{ERKANNT}“ und genau einem Arbeitsort für alle Tests dieses Ordners. Dann im Projektordner, "
    f"im Hintergrund, {settings.KIPM_TESTDIENST_AUFRUF} testen T-<Nummer> (samt Änderungen ohne "
    "Commit). Nur kurze Prüfungen unter einer Minute laufen ohne Eintrag am PC."
)
_STEHT_AN = (
    "Diese Tests stehen an. Fällige ausführen oder Fred sagen, dass sie offen sind; Tests der "
    "Art hand führt Fred aus. Zu einem fehlgeschlagenen Test Fred ein Issue vorschlagen, wenn "
    "noch keines offen ist."
)
_FRAGE = (
    "Die Testliste des Projekts. Welche dieser Tests berührt der Auftrag? Fehlt ein Test für "
    "eine neue Nahtstelle, lege ihn an (kipm_test_anlegen); ist einer überholt, schlage Fred die "
    "Änderung vor (kipm_test_aendern)."
)
_ZUM_AUFTRAG = (
    "Diese Tests gehören zu diesem Auftrag und werden mit seinem Ergebnis fällig; danach "
    "ausführen. Fehlt einer für das, was du änderst, lege ihn an (kipm_test_anlegen)."
)
_KEIN_TEST = (
    "Kein Test der Testliste gehört zu diesem Auftrag. Fehlt einer für das, was du änderst, "
    "lege ihn an (kipm_test_anlegen)."
)
_JETZT = (
    "Zu diesem Ergebnis sind Tests fällig. Führe sie jetzt auf dem neuen Stand aus. Tests der "
    "Art hand führt Fred aus: sag ihm, welche anstehen."
)
_NACH_AENDERUNG = (
    "Zu dieser Änderung sind Tests fällig. Führe sie jetzt auf dem gemeldeten Stand aus. Tests "
    "der Art hand führt Fred aus: sag ihm, welche anstehen."
)


_SERVER = (
    " Ort server: die Ausführung im Projektordner im Hintergrund starten und weiterarbeiten; sie "
    "endet mit dem Ergebnis, zu melden ist nichts. Testserver nicht erreichbar: Fred sagen, "
    "nicht auf den PC ausweichen."
)
_PC = (
    " Ort pc: kipm_test_beginnen, die Ausführung, dann kipm_test_ergebnis mit lauf, befehl, stand "
    "und ausgang."
)


def _mit_ort(hinweis: str, tests: list[Test]) -> str:
    """Wie die genannten Tests auszuführen sind, je Ort nur, wenn er vorkommt."""
    orte = {ort_jetzt(t) for t in tests}
    server = _SERVER if orte & {Test.SERVER, Test.BEIDES} else ""
    return hinweis + server + (_PC if Test.PC in orte else "")


def _kurz(test: Test, *, mit_ausfuehrung: bool = False) -> dict:
    """Ein Test in einer Erinnerung: der Zustand für die Anzeige (``zustand_jetzt``) und der
    letzte Lauf mit seiner Nummer. Die Ausführung nur, wo sie gleich gebraucht wird."""
    lauf = letzter_lauf(test)
    daten = {
        "kennung": test.kennung,
        "name": _bereinigt(test.name),
        "art": test.art,
        "ort": ort_jetzt(test),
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
            "ungesichert": lauf.ungesichert,
            "beendet": lauf.beendet_am.isoformat(timespec="minutes") if lauf.beendet_am else None,
        },
    }
    if mit_ausfuehrung:
        daten["ausfuehrung"] = _bereinigt(aufruf(test))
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
        len(tests),
        _mit_ort(_STEHT_AN, sichtbar) if sichtbar else "",
        sichtbar,
        mit_ausfuehrung=True,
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
    hinweis = _mit_ort(_JETZT, faellig) if faellig else ""
    return _erinnerung(len(tests), hinweis, faellig, mit_ausfuehrung=True)


def fuer_aenderung(projekt: Projekt, dateien, stand) -> dict:
    """Nach einer gemeldeten Änderung ohne Auftrag (``aenderung_melden``): die fälligen Tests, die
    sie berührt, mit Ausführung; auch ein Test, der schon vorher fällig war. Speichert nichts."""
    tests = _in_betrieb(projekt)
    pfade, stand = _aenderung_angaben(dateien, stand)
    beruehrt = _von_aenderung_beruehrt(tests, pfade, stand)
    faellig = [t for t in beruehrt if zustand_jetzt(t) == Test.FAELLIG]
    hinweis = _mit_ort(_NACH_AENDERUNG, faellig) if faellig else ""
    return _erinnerung(len(tests), hinweis, faellig, mit_ausfuehrung=True)


def hinweis_nach_beginn(lauf: Testlauf) -> str | None:
    """Nach dem Beginn eines Serverlaufs: wie es ohne den Chat weitergeht. Am PC nichts."""
    if not lauf.laufkennung or lauf.ausgang != Testlauf.LAEUFT:
        return None
    return (
        "Der Test läuft auf dem Testserver, auch wenn der PC aus ist. Beginn und Ergebnis holt "
        "KI-PM selbst ab; zu melden ist nichts. Arbeite weiter und sieh später mit kipm_tests "
        "nach. Ist er dann fehlgeschlagen, schlage Fred ein Issue vor."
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


def _uebersprungen_text(lauf: Testlauf) -> str:
    """Bei einem abgeholten Lauf, wie viele Tests nicht liefen; leer bei keinem."""
    if not lauf.abgeholt_am or lauf.uebersprungen_zahl == 0:
        return ""
    if lauf.uebersprungen_zahl is None:
        return "Zahl der Übersprungenen unbekannt"
    return f"{lauf.uebersprungen_zahl} übersprungen"


def _lauf_zeile(lauf: Testlauf, jetzt) -> dict:
    """Ein Lauf in der Anzeige, immer mit seiner Nummer; ein voller Commit in Kurzform."""
    voller_commit = re.fullmatch(r"[0-9a-f]{40}", lauf.stand)
    stand = lauf.stand[:10] if voller_commit else lauf.stand
    return {
        "lauf": lauf.pk,
        "ausgang": lauf.ausgang,
        "ausgang_wort": lauf.get_ausgang_display(),
        "stand": stand + (_UNGESICHERT if lauf.ungesichert else ""),
        "befehl": lauf.befehl,
        "begonnen": lauf.begonnen_am,
        "beendet": lauf.beendet_am,
        "gemeldet_von": lauf.gemeldet_von,
        "ohne_ergebnis": _ohne_ergebnis(lauf, jetzt),
        "laufkennung": lauf.laufkennung,
        "rueckgabe": lauf.rueckgabe,
        "grund": lauf.grund,
        "hinweise": lauf.hinweise,
        "uebersprungen": lauf.uebersprungen,
        "uebersprungen_text": _uebersprungen_text(lauf),
        "abgeholt": lauf.abgeholt_am,
        "ausgabe": lauf.ausgabe if lauf.laufkennung else "",
    }


def _ort_text(test: Test) -> str:
    """Der Ort in Worten für den Kasten; leer bei einem Test von Hand."""
    if test.ort == Test.PC:
        return f"PC ({test.ort_grund})"
    return dict(Test.ORTE).get(ort_jetzt(test), "")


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
    beim Melden zurück (``seitenstand``). ``abschalten`` steht bei jedem Test in Betrieb."""
    laeufe = [_lauf_zeile(x, jetzt) for x in test.laeufe.all()[:LAEUFE_IM_UEBERBLICK]]
    von_hand = test.art == Test.VON_HAND
    lauf = letzter_lauf(test)
    letzter = _lauf_zeile(lauf, jetzt) if lauf else None
    stand = _seitenstand(
        test, letzter["lauf"] if letzter else None, letzter["ausgang"] if letzter else ""
    )
    return {
        "kennung": test.kennung,
        "nummer": test.nummer,
        "name": test.name,
        "beschreibung": test.beschreibung,
        "ausfuehrung": test.ausfuehrung,
        "serveraufruf": aufruf(test) if ort_jetzt(test) == Test.SERVER else "",
        "ort": _ort_text(test),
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
        "abschalten": {"gesperrt": gesperrt, "revision": test.revision}
        if zustand != Test.NICHT_MEHR_GEBRAUCHT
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
