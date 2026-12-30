"""Django-Einstellungen für Server-KI-PM.

Grundsätze: eine SQLite-Datei außerhalb des Quellcodes im Ordner ``daten`` (nicht im
Repository), Geheimnis aus Umgebungsvariable oder lokaler Datei, keine
Django-Verwaltungsoberfläche, serverseitig gerenderte Seiten.
"""

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATEN_DIR = Path(os.environ.get("KIPM_DATEN_DIR", BASE_DIR / "daten"))
DATEN_DIR.mkdir(parents=True, exist_ok=True)


def _geheimnis() -> str:
    """Geheimer Schlüssel aus Umgebung oder lokaler Datei; wird einmalig erzeugt."""
    aus_umgebung = os.environ.get("KIPM_SECRET_KEY")
    if aus_umgebung:
        return aus_umgebung
    datei = DATEN_DIR / ".secret_key"
    if not datei.exists():
        datei.write_text(secrets.token_urlsafe(50), encoding="utf-8")
    return datei.read_text(encoding="utf-8").strip()


SECRET_KEY = _geheimnis()
DEBUG = os.environ.get("KIPM_DEBUG", "1") == "1"
ALLOWED_HOSTS = [
    h for h in os.environ.get("KIPM_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h
]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "steuerung",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "kipm.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "steuerung.kontext.projektfilter",
            ],
        },
    },
]

WSGI_APPLICATION = "kipm.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATEN_DIR / "kipm.sqlite3",
        # Tests gegen eine Datei statt Speicher, damit Sperren wie im Betrieb wirken.
        "TEST": {"NAME": DATEN_DIR / "test_kipm.sqlite3"},
        "OPTIONS": {
            # IMMEDIATE: Schreibtransaktionen sperren sofort; passt zu exklusiven Übernahmen.
            "transaction_mode": "IMMEDIATE",
            "init_command": (
                "PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000; PRAGMA foreign_keys=ON;"
            ),
        },
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "anmelden"
LOGIN_REDIRECT_URL = "projekte"
LOGOUT_REDIRECT_URL = "anmelden"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
CSRF_TRUSTED_ORIGINS = [
    f"https://{h}" for h in ALLOWED_HOSTS if h not in ("localhost", "127.0.0.1")
]
# Öffentliche Adresse für KI-Programme (z. B. Tunnel mit echtem Zertifikat); leer = Heimnetzadresse.
KIPM_OEFFENTLICHE_URL = os.environ.get("KIPM_OEFFENTLICHE_URL", "")


def _zahl(name: str, standard: int) -> int:
    return int(os.environ.get(name, standard))


MIB = 1024 * 1024
# Früher hochgeladene Dateien; nie unter STATIC_ROOT, nie direkt ausgeliefert.
KIPM_ABLAGE_DIR = Path(os.environ.get("KIPM_ABLAGE_DIR", DATEN_DIR / "ablage"))
# Schreibt kipm-kopieren als root (03-Server/skripte/kopieren.py); der Dienst liest nur, darum nicht im Datenordner.
KIPM_KOPIE_STAND = Path("/var/lib/kipm-kopie/kopie-stand.json")
# Ausgang des letzten Abrufs beim Testserver; schreibt kipm-testergebnisse (KIPM-70)
KIPM_TESTDIENST_STAND = Path("/var/lib/kipm-testdienst/stand.json")
# So startet ein Chat am PC einen Test auf dem Testserver; steht bei jedem Server-Test (tests_liste.aufruf).
KIPM_TESTDIENST_AUFRUF = os.environ.get(
    "KIPM_TESTDIENST_AUFRUF", "python C:/AIProgramming/Server-KI-PM/05-Testdienst/pc/testdienst.py"
)
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * MIB
KIPM_GITHUB_API = os.environ.get("KIPM_GITHUB_API", "https://api.github.com")
# Sekunden je GitHub-Anfrage; die Seiten warten darauf, deshalb knapp.
KIPM_GITHUB_ZEIT = _zahl("KIPM_GITHUB_ZEIT", 8)
KIPM_KONTEXT_BUDGET = _zahl("KIPM_KONTEXT_BUDGET", 12_000)

if os.environ.get("KIPM_HINTER_PROXY") == "1":
    # Caddy terminiert TLS und setzt X-Forwarded-Proto; nur so erkennt Django HTTPS.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

LANGUAGE_CODE = "de"
TIME_ZONE = "Europe/Vienna"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = DATEN_DIR / "static"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
