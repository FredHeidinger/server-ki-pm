"""Oberfläche der Werkbank-Anbindung: Verwaltung unter „Konto & KI verbinden“, Ausführungsweg und
Zielwerkbank am Auftrag, Bauplan und Aktionen. Nur Dienstaufrufe (``werkbank``) und Darstellung.

Zustände stehen als Wort da, nicht erlaubte Aktionen sind abgeschaltet mit Grund, alles geht ohne
JavaScript. Zahlen sind gezählte Stände der Werkbank, keine erfundenen Prozentwerte.
"""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import abgleich, dienst, werkbank, werkbank_aktionen, werkbank_lauf
from .models import (
    AUSFUEHRUNG_AKTIV,
    Auftrag,
    Projekt,
    WerkbankAktion,
    WerkbankAusfuehrung,
    WerkbankInstanz,
    WerkbankOperation,
    WerkbankProjektbindung,
    WerkbankZuweisung,
)

#: Paketstände ohne eigene Arbeit: sie zählen in „n von m Paketen erledigt“ nicht mit (TA-4).
OHNE_ZAEHLUNG = ("ersetzt", "zerlegt")

ZUSTAND_TEXT = {
    "plant": "plant",
    "laeuft": "läuft",
    "wartet_antwort": "wartet auf deine Antwort",
    "wartet_freigabe": "wartet auf deine Freigabe",
    "fehler": "Fehler, wartet auf dich",
    "unklar": "Ausgang unklar, wartet auf dich",
    "offline": "offline (Netz weg)",
    "halt_angefordert": "Halt angefordert, noch nicht bestätigt",
    "angehalten": "angehalten",
    "abbruch_angefordert": "Abbruch angefordert, noch nicht bestätigt",
    "abgebrochen": "Abbruch bestätigt",
    "abschluss_gemeldet": "Abschluss gemeldet",
    "abgeschlossen": "abgeschlossen",
    "beendet": "beendet (Bearbeitung geändert)",
}
AKTION_TEXT = {
    "ausstehend": "gesendet, noch nicht angewendet",
    "angenommen": "von der Werkbank angenommen",
    "ausgefuehrt": "angewendet",
    "veraltet": "veraltet",
    "fehlgeschlagen": "fehlgeschlagen",
    "unklar": "Ausgang unklar",
}
AKTION_NAME = {
    "antworten": "Antwort",
    "start_freigeben": "Start freigegeben",
    "uebernahme_freigeben": "Übernahme freigegeben",
    "weiterbauen": "Weiterbauen",
    "bearbeitung_beenden": "Bearbeitung ändern",
    "abbrechen": "Abbrechen",
}


def _akteur(request: HttpRequest) -> dienst.Akteur:
    return dienst.Akteur.aus_benutzer(request.user)


def _fehler(request: HttpRequest, fehler: Exception) -> None:
    messages.error(request, str(fehler))


# --- Verwaltung unter „Konto & KI verbinden“ -------------------------------------------------


def _adresse(request: HttpRequest) -> str:
    basis = (settings.KIPM_OEFFENTLICHE_URL or f"{request.scheme}://{request.get_host()}/").rstrip(
        "/"
    )
    return f"{basis}/api/werkbank/v1/"


def verwaltung(request: HttpRequest) -> dict:
    """Kontext für die Werkbank-Verwaltung; der neue Schlüssel steht genau einmal da."""
    neu = request.session.pop("neue_werkbank", None)
    instanzen = []
    for i in (
        WerkbankInstanz.objects.select_related("bindung")
        .prefetch_related("erlaubte_projekte", "projekte__projekt")
        .order_by("name")
    ):
        i.gesperrt = i.bindung is None or i.bindung.widerrufen_am is not None
        i.loeschbar = not werkbank.instanz_benutzt(i)
        i.zugang = werkbank.zugang_stand(i)
        # Abgelaufen oder widerrufen erklärt die Stille; die 90-s-Marke entfällt dann.
        i.keine_antwort = i.zugang["art"] in ("gueltig", "bald") and werkbank.nicht_erreichbar(i)
        i.erlaubt_ids = {p.pk for p in i.erlaubte_projekte.all()}
        i.offene_konflikte = list(i.konflikte.filter(geklaert_am__isnull=True).order_by("pk"))
        i.bindungen = list(
            i.projekte.select_related("projekt", "arbeitsort").order_by("projekt__name", "id")
        )
        for b in i.bindungen:
            # WB06: je Arbeitsort eine Bindung; eine alte Bindung ohne Ort zeigt den aktuellen
            # ersten bestätigten Ort des Projekts (später bestätigt oder geändert).
            b.ort = werkbank.bindungsort(b)
            b.ort_unbestaetigt = (
                None if b.ort else b.projekt.arbeitsorte.filter(aktiv=True).order_by("id").first()
            )
            b.code = werkbank.kopplungscode(i, None, _adresse(request), bindung=b)
            b.vollmacht = werkbank._teilmodule()[0].vollmacht(b)
        instanzen.append(i)
    return {
        "werkbaenke": instanzen,
        "neue_werkbank": neu,
        "werkbank_adresse": _adresse(request),
        "werkbank_server_id": werkbank.server_id(),
        "werkbank_projekte": Projekt.objects.filter(aktiv=True).order_by("name"),
    }


def _projekte_aus(request: HttpRequest) -> list[Projekt]:
    ids = [int(x) for x in request.POST.getlist("projekt") if x.isdigit()]
    return list(Projekt.objects.filter(pk__in=ids, aktiv=True))


@login_required
@require_POST
def werkbank_anlegen(request: HttpRequest) -> HttpResponse:
    try:
        instanz, schluessel = werkbank.instanz_anlegen(
            _akteur(request),
            name=request.POST.get("name", ""),
            projekte=_projekte_aus(request),
            gueltig_tage=int(request.POST.get("tage") or 90),
        )
        request.session["neue_werkbank"] = {
            "name": instanz.name,
            "schluessel": schluessel,
            "code": werkbank.kopplungscode(instanz, schluessel, _adresse(request)),
        }
    except (dienst.DienstFehler, ValueError) as fehler:
        _fehler(request, fehler)
    return redirect(reverse("verbindungen") + "#werkbank")


def _instanz(pk: int) -> WerkbankInstanz:
    return get_object_or_404(WerkbankInstanz.objects.select_related("bindung"), pk=pk)


@login_required
@require_POST
def werkbank_pflegen(request: HttpRequest, instanz_id: int, wahl: str) -> HttpResponse:
    instanz = _instanz(instanz_id)
    akteur = _akteur(request)
    try:
        if wahl == "aktiv":
            werkbank.instanz_aktiv_setzen(akteur, instanz, request.POST.get("aktiv") == "1")
        elif wahl == "projekte":
            werkbank.instanz_projekte_setzen(akteur, instanz, _projekte_aus(request))
            messages.success(request, f"Erlaubte Projekte von „{instanz.name}“ gespeichert.")
        elif wahl in ("pausieren", "fortsetzen"):
            projekt = get_object_or_404(Projekt, pk=int(request.POST.get("projekt") or 0))
            werkbank.projekt_pausieren(akteur, instanz, projekt, pausiert=wahl == "pausieren")
            messages.success(
                request,
                f"„{instanz.name}“ ist für „{projekt.name}“ "
                + ("pausiert: KI-PM weist sie dort ab." if wahl == "pausieren" else "fortgesetzt."),
            )
        elif wahl == "automatik":
            bindung = get_object_or_404(
                WerkbankProjektbindung, pk=int(request.POST.get("bindung") or 0), instanz=instanz
            )
            an = request.POST.get("an") == "1"
            werkbank.automatik_setzen(akteur, bindung, an=an)
            messages.success(
                request,
                f"Automatische Zuweisung an „{instanz.name}“ für „{bindung.projekt.name}“ "
                + ("eingeschaltet." if an else "ausgeschaltet."),
            )
        elif wahl == "erneuern":
            if request.POST.get("bestaetigt") != "1":
                raise dienst.DienstFehler(
                    "Bitte bestätigen, dass der bisherige Schlüssel danach nicht mehr gilt."
                )
            schluessel = werkbank.instanz_erneuern(
                akteur, instanz, gueltig_tage=int(request.POST.get("tage") or 90)
            )
            instanz = _instanz(instanz.pk)
            request.session["neue_werkbank"] = {
                "name": instanz.name,
                "schluessel": schluessel,
                "code": werkbank.kopplungscode(instanz, schluessel, _adresse(request)),
                "erneuert": True,
            }
        elif wahl == "konflikte":
            if request.POST.get("bestaetigt") != "1":
                raise dienst.DienstFehler(
                    "Bitte bestätigen, dass du den Stand der unbekannten Ausführungen geprüft hast."
                )
            anzahl = werkbank.konflikte_klaeren(akteur, instanz)
            messages.success(
                request, f"{anzahl} unbekannte Ausführung(en) von „{instanz.name}“ geklärt."
            )
        elif wahl == "widerrufen":
            werkbank.instanz_widerrufen(akteur, instanz, request.POST.get("grund", ""))
            messages.success(request, f"Der Zugang von „{instanz.name}“ ist widerrufen.")
        elif wahl == "loeschen":
            name = instanz.name
            werkbank.instanz_loeschen(akteur, instanz)
            messages.success(request, f"Werkbank „{name}“ ist gelöscht.")
        else:
            raise Http404
    except (dienst.DienstFehler, ValueError) as fehler:
        _fehler(request, fehler)
    return redirect(reverse("verbindungen") + "#werkbank")


# --- Am Auftrag ------------------------------------------------------------------------------


def auftrag_daten(auftrag: Auftrag) -> dict | None:
    """Alles für den Abschnitt „Ausführung“ am Auftrag, oder None, wenn er nichts zeigen muss."""
    zuweisung = (
        WerkbankZuweisung.objects.select_related("instanz", "projektbindung")
        .filter(auftrag=auftrag)
        .first()
    )
    ziele = list(
        WerkbankProjektbindung.objects.select_related("instanz", "projekt", "arbeitsort")
        .filter(
            projekt=auftrag.projekt,
            instanz__aktiv=True,
            instanz__erlaubte_projekte=auftrag.projekt,
        )
        .order_by("instanz__name", "id")
    )
    geplant = auftrag.aktuelle_revision.arbeitsort_id if auftrag.revision_nr else None
    vorschlag = None
    for t in ziele:  # WB06: bei mehreren Arbeitsorten nennt die Wahl den Ort
        ort = werkbank.bindungsort(t)
        t.ortname = ort.name if ort else ""
        if vorschlag is None and ort is not None and ort.pk == geplant:
            vorschlag = t.pk  # Gegenprüfung WB06 (R1): der geplante Arbeitsort ist vorgewählt
    ausf = auftrag.ausfuehrungen.order_by("-id").first()
    if zuweisung is None and (not ziele or auftrag.ist_endzustand):
        return None
    aktiv = ausf is not None and ausf.zustand in AUSFUEHRUNG_AKTIV
    daten: dict = {
        "zuweisung": zuweisung,
        "ziele": ziele,
        "vorschlag": vorschlag,
        "darf_zuweisen": (
            auftrag.zustand in (Auftrag.ENTWURF, Auftrag.FREIGEGEBEN)
            and not aktiv
            and not auftrag.hat_bearbeiter
            and bool(ziele)
        ),
        "darf_aufheben": zuweisung is not None and not auftrag.hat_bearbeiter and ausf is None,
        "kontext_gebunden": bool(zuweisung and zuweisung.kontext_sha256),
        "warten_auf_werkbank": (
            zuweisung is not None
            and auftrag.zustand == Auftrag.FREIGEGEBEN
            and bool(zuweisung.kontext_sha256)
        ),
        "ausfuehrung": ausf,
        "aktiv": aktiv,
    }
    if zuweisung is not None:
        from . import werkbank_verbund

        daten["keine_antwort"] = werkbank.nicht_erreichbar(zuweisung.instanz)
        daten["bereit"] = zuweisung.projektbindung
        mitglieder = werkbank_verbund.mitglieder(zuweisung)
        daten["verbund"] = mitglieder
        daten["verbund_ids"] = [m.pk for m in mitglieder]
        daten["fassung_2"] = werkbank_verbund.braucht_fassung_2(auftrag)
        daten["verbund_kandidaten"] = list(
            WerkbankProjektbindung.objects.select_related("projekt", "arbeitsort")
            .filter(instanz=zuweisung.instanz, arbeitsort__isnull=False, projekt__aktiv=True)
            .exclude(pk=zuweisung.projektbindung_id)
            .order_by("projekt__name")
        )
    if ausf is not None:
        daten.update(_ausfuehrung_daten(ausf))
    return daten


def aktive_ausfuehrung(auftrag: Auftrag) -> WerkbankAusfuehrung | None:
    """Die laufende Werkbank-Ausführung des Auftrags, sonst None."""
    return auftrag.ausfuehrungen.filter(zustand__in=AUSFUEHRUNG_AKTIV).order_by("-id").first()


def halt_grund(ausf: WerkbankAusfuehrung) -> str:
    """Warum „Bearbeitung ändern“ und „Abbrechen“ gerade nicht gehen; leer, wenn sie gehen."""
    if ausf.zustand not in AUSFUEHRUNG_AKTIV:
        return "Die Ausführung ist beendet."
    if ausf.zustand in ("abschluss_gemeldet", "abgeschlossen"):
        return "Der Abschluss ist schon gespeichert."
    if ausf.halt_zweck:
        return "Es ist schon ein Halt angefordert; er wartet auf die Bestätigung der Werkbank."
    return ""


def _ausfuehrung_daten(ausf: WerkbankAusfuehrung) -> dict:
    pakete = werkbank_lauf.bauplan(ausf)
    autorisiert = WerkbankOperation.objects.filter(ausfuehrung=ausf, art="schritt")
    bedarf = [b for b in ausf.bedarf if b.get("offen")]
    # Grund des letzten Fehlers, der den ganzen Auftrag betrifft (auch ein Halt der Werkbank);
    # ist er nicht mehr offen, stünde er sonst nur noch im Verlauf (Testlauf KTL-1, P17).
    letzter_fehler = next(
        (
            b
            for b in reversed(ausf.bedarf)
            if b.get("typ") in ("fehler", "unklar") and (b.get("paket") or "root") == "root"
        ),
        None,
    )
    if letzter_fehler is not None and letzter_fehler.get("offen"):
        letzter_fehler = None  # ein offener Fehler steht schon oben im Kasten
    aktionen = list(ausf.aktionen.order_by("-id")[:20])
    instanz = ausf.projektbindung.instanz
    for a in aktionen:
        a.name_text = AKTION_NAME.get(a.art, a.art)
        a.zustand_text = AKTION_TEXT.get(a.zustand, a.zustand)
        a.unbeantwortet = werkbank_aktionen.unbeantwortet(a, instanz)
    teil_abschluss = werkbank._teilmodule()[0]
    abschluss = teil_abschluss.abschlussbericht(ausf)
    repo_namen = {
        m["repo_id"]: m["arbeitsort"]["name"] for m in ausf.snapshot.get("zielverbund", [])
    }
    integriert = [
        {
            "paket": p["paket"],
            "repo": repo_namen.get(p["integration"]["repo_id"], p["integration"]["repo_id"]),
            "commit": p["integration"]["commit"],
            "repo_id": p["integration"]["repo_id"],
        }
        for p in ausf.pakete
        if p.get("integration")
    ]
    grund_halt = halt_grund(ausf)
    return {
        "zustand_text": ZUSTAND_TEXT.get(ausf.zustand, ausf.zustand),
        "pakete": pakete,
        "pakete_erledigt": sum(1 for p in pakete if p["stand"] == "erledigt"),
        # TA-4: ein ersetzter oder zerlegter Altname ist keine eigene Arbeit; er bleibt im Bauplan
        # sichtbar, zählt aber nicht mit, sonst wird „n von m“ nie voll.
        "pakete_zaehlen": sum(1 for p in pakete if p["stand"] not in OHNE_ZAEHLUNG),
        "schritte_gesamt": autorisiert.count(),
        "bedarf": bedarf,
        "letzter_fehler": letzter_fehler,
        "aktionen": aktionen,
        "unbeantwortet": [a for a in aktionen if a.unbeantwortet],
        "letzter_kontakt": instanz.letzter_kontakt,
        "abschluss": abschluss,
        "integriert": integriert,
        "veroeffentlichung": abgleich.veroeffentlichung_anzeige(ausf, integriert),
        "repo_namen": repo_namen,
        "kriterien_nachweis": teil_abschluss.kriterien_nachweis(ausf),
        "halt_grund": grund_halt,
        "halt_moeglich": not grund_halt,
        "kann_weiterbauen": any(b.get("typ") in ("fehler", "unklar") for b in bedarf),
        "abweichungen": werkbank_lauf.abweichungen(ausf),
        "weiterbauen_offen": next(
            (
                a
                for a in aktionen
                if a.art == "weiterbauen" and a.zustand in werkbank_aktionen.OFFEN
            ),
            None,
        ),
    }


@login_required
@require_POST
def auftrag_zuweisen(request: HttpRequest, auftrag_id: int) -> HttpResponse:
    auftrag = get_object_or_404(Auftrag, pk=auftrag_id)
    ziel = WerkbankProjektbindung.objects.filter(pk=request.POST.get("ziel") or 0).first()
    akteur = _akteur(request)
    if request.POST.get("wahl") == "aufheben":
        try:
            werkbank.zuweisung_aufheben(akteur, auftrag)
            messages.success(request, f"{auftrag.nummer} gehört wieder keinem Werkbank-Ziel.")
        except dienst.DienstFehler as fehler:
            _fehler(request, fehler)
    elif request.POST.get("wahl") == "verbund":
        ids = [int(i) for i in request.POST.getlist("mitglied") if str(i).isdigit()]
        gefunden = {b.pk: b for b in WerkbankProjektbindung.objects.filter(pk__in=ids)}
        try:
            if len(gefunden) != len(set(ids)):
                raise dienst.DienstFehler("Ein gewähltes Repository gibt es nicht mehr.")
            werkbank.verbund_setzen(akteur, auftrag, [gefunden[i] for i in ids])
            messages.success(
                request,
                f"Zielverbund von {auftrag.nummer} gespeichert"
                + (f": {len(ids)} weitere(s) Repository." if ids else ": nur das Ziel."),
            )
        except dienst.DienstFehler as fehler:
            _fehler(request, fehler)
    elif ziel is None:
        messages.error(request, "Bitte eine Werkbank wählen.")
    else:
        try:
            werkbank.zuweisen(akteur, auftrag, ziel, freigeben=request.POST.get("freigeben") == "1")
            messages.success(
                request,
                f"{auftrag.nummer} ist {ziel.instanz.name} zugewiesen"
                + (" und freigegeben." if request.POST.get("freigeben") == "1" else "."),
            )
        except dienst.DienstFehler as fehler:
            _fehler(request, fehler)
    return redirect(reverse("auftrag_detail", kwargs={"auftrag_id": auftrag.pk}) + "#werkbank")


@login_required
@require_POST
def ausfuehrung_aktion(request: HttpRequest, ausfuehrung_id: int) -> HttpResponse:
    ausf = get_object_or_404(
        WerkbankAusfuehrung.objects.select_related("auftrag"), pk=ausfuehrung_id
    )
    p = request.POST
    try:
        aktion = werkbank.aktion_erstellen(
            _akteur(request),
            ausf,
            p.get("art", ""),
            erwartet_zustand=p.get("erwartet") or None,
            frage_id=p.get("frage_id", ""),
            text=p.get("text", ""),
            freigabe_id=p.get("freigabe_id", ""),
            paket=p.get("paket", ""),
        )
        if getattr(aktion, "schon_gesendet", False):
            messages.info(
                request,
                f"Weiterbauen war schon gesendet ({timezone.localtime(aktion.erstellt_am):%H:%M}); "
                "es wirkt nur einmal.",
            )
        elif aktion.art == "weiterbauen":
            messages.success(
                request,
                "Weiterbauen ist gesendet. Die Werkbank holt es beim nächsten Abgleich ab "
                "(alle paar Sekunden) und setzt fort.",
            )
        else:
            messages.success(
                request, "Gesendet. Die Werkbank bestätigt, sobald sie es angewendet hat."
            )
    except dienst.DienstFehler as fehler:
        _fehler(request, fehler)
    return redirect(reverse("auftrag_detail", kwargs={"auftrag_id": ausf.auftrag_id}) + "#werkbank")


__all__ = [
    "AKTION_NAME",
    "WerkbankAktion",
    "auftrag_daten",
    "ausfuehrung_aktion",
    "auftrag_zuweisen",
    "verwaltung",
    "werkbank_anlegen",
    "werkbank_pflegen",
]
