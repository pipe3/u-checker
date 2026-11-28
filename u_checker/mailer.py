import email.utils
import logging
import os
import smtplib
from datetime import date
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import List, Optional

from u_checker.checker import Person

logger = logging.getLogger(__name__)

IMAP_SENT_ORDNER_DEFAULT = "INBOX.Sent"

SMTP_HOST = os.getenv("SMTP_HOST", "localhost")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", "")
KOMMANDANTEN_CC = [e.strip() for e in os.getenv("KOMMANDANTEN_CC", "").split(",") if e.strip()]
ZUSAMMENFASSUNG_AN = [e.strip() for e in os.getenv("ZUSAMMENFASSUNG_AN", "").split(",") if e.strip()]

TEMPLATE_PATH = Path(__file__).parent / "templates" / "email.txt"

DEFAULT_EMAIL_BETREFF = "Handlungsbedarf: Ablaufende Untersuchungen"
DEFAULT_ZUSAMMENFASSUNG_BETREFF = "Übersicht ablaufende Untersuchungen"
DEFAULT_ZUSAMMENFASSUNG_TEMPLATE = (
    "Übersicht ablaufende Untersuchungen – Stand {datum}\n\n"
    "{zusammenfassung}\n\n"
    "---\n"
    "Gesamt: {anzahl_personen} Person(en) mit Handlungsbedarf "
    "({anzahl_abgelaufen} abgelaufen, {anzahl_warnung} Warnung)"
)


def _load_template() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def _format_pruefung(p) -> str:
    datum_str = p.datum.strftime("%d.%m.%Y")
    status_str = "[ABGELAUFEN]" if p.status == "abgelaufen" else "[WARNUNG]"
    return f"  - {p.beschreibung}: fällig am {datum_str} {status_str}"


def _build_message(person: Person, template: str, kommandanten_cc: list, betreff: str) -> dict:
    pruefungen_liste = "\n".join(_format_pruefung(p) for p in person.pruefungen)
    body = template.format(
        vorname=person.vorname,
        nachname=person.nachname,
        pruefungen_liste=pruefungen_liste,
    )
    return {
        "to": person.email,
        "cc": kommandanten_cc if person.hat_abgelaufene else [],
        "subject": betreff,
        "body": body,
    }


def _smtp_connect_and_send(smtp_config: dict, from_addr: str, to_addrs: list, mime: MIMEMultipart) -> None:
    """Baut die SMTP-Verbindung auf (SSL/STARTTLS je nach Port) und versendet das MIME-Objekt."""
    host = smtp_config.get("host") or SMTP_HOST
    port = int(smtp_config.get("port") or SMTP_PORT)
    user = smtp_config.get("user") or SMTP_USER
    password = smtp_config.get("password") or SMTP_PASSWORD

    if port == 465:
        ctx = smtplib.SMTP_SSL(host, port, timeout=10)
    else:
        ctx = smtplib.SMTP(host, port, timeout=10)
    with ctx as server:
        if port != 465:
            server.starttls()
        if user and password:
            server.login(user, password)
        server.sendmail(from_addr, to_addrs, mime.as_string())


def _append_to_sent(imap_connection, mime: MIMEMultipart, sent_ordner: Optional[str] = None) -> None:
    """Legt eine Kopie der versendeten Mail im Sent-Ordner ab (best-effort, nie kritisch für den Versand)."""
    if imap_connection is None:
        return
    ordner = sent_ordner or IMAP_SENT_ORDNER_DEFAULT
    try:
        imap_connection.append(ordner, "\\Seen", None, mime.as_bytes())
    except Exception:
        logger.warning("IMAP-APPEND in Sent-Ordner %r fehlgeschlagen", ordner, exc_info=True)


def _send(
    msg: dict,
    smtp_config: dict,
    *,
    imap_connection=None,
    sent_ordner: Optional[str] = None,
) -> None:
    from_addr = smtp_config.get("from_addr") or SMTP_FROM
    to = msg["to"]
    to_list = to if isinstance(to, list) else [to]
    cc = msg.get("cc", [])

    mime = MIMEMultipart()
    mime["From"] = from_addr
    mime["To"] = ", ".join(to_list)
    mime["Subject"] = msg["subject"]
    if cc:
        mime["Cc"] = ", ".join(cc)
    mime.attach(MIMEText(msg["body"], "plain", "utf-8"))

    _smtp_connect_and_send(smtp_config, from_addr, to_list + cc, mime)
    _append_to_sent(imap_connection, mime, sent_ordner)


_UMLAUTE_ALS_GRUNDBUCHSTABE = str.maketrans({"ä": "a", "ö": "o", "ü": "u"})


def _namens_sortierschluessel(person: Person) -> tuple:
    """Alphabetisch nach Nachname, dann Vorname.

    Ohne Unterschied zwischen Groß- und Kleinschreibung; Umlaute zählen wie der
    Grundbuchstabe, ß wie ss (casefold).
    """
    def norm(text: str) -> str:
        return text.casefold().translate(_UMLAUTE_ALS_GRUNDBUCHSTABE)

    return (norm(person.nachname), norm(person.vorname))


def _build_zusammenfassung(
    persons: List[Person],
    zusammenfassung_an: list,
    template: Optional[str] = None,
    betreff: Optional[str] = None,
    typ_reihenfolge: Optional[List[str]] = None,
) -> dict:
    """Baut die Übersichtsmail: ein Block je Prüfungstyp, darin ABGELAUFEN vor WARNUNG,
    jeweils alphabetisch.

    Die Blöcke stehen in der Reihenfolge von `typ_reihenfolge` (Feld „Aktive
    Prüfungstypen“); Typen, die dort fehlen, kommen alphabetisch ans Ende.
    Überschrift eines Blocks ist die MP-Feuer-Beschreibung des Typs.
    """
    effective_template = template if template is not None else DEFAULT_ZUSAMMENFASSUNG_TEMPLATE
    effective_betreff = betreff if betreff is not None else DEFAULT_ZUSAMMENFASSUNG_BETREFF
    heute = date.today()

    nach_typ: dict = {}
    for person in persons:
        for pr in person.pruefungen:
            nach_typ.setdefault(pr.typ, []).append((person, pr))

    reihenfolge = [t for t in (typ_reihenfolge or []) if t in nach_typ]
    reihenfolge += sorted(t for t in nach_typ if t not in reihenfolge)

    zeilen = []
    anzahl_abgelaufen = 0
    anzahl_warnung = 0
    for typ in reihenfolge:
        eintraege = sorted(
            nach_typ[typ],
            key=lambda e: (_namens_sortierschluessel(e[0]), e[1].datum),
        )
        abgelaufen = [(p, pr) for p, pr in eintraege if pr.status == "abgelaufen"]
        warnungen = [(p, pr) for p, pr in eintraege if pr.status == "warnung"]
        anzahl_abgelaufen += len(abgelaufen)
        anzahl_warnung += len(warnungen)

        if zeilen:
            zeilen.append("")
        zeilen.append(eintraege[0][1].beschreibung or typ)

        if abgelaufen:
            zeilen.append("  ABGELAUFEN:")
            for person, pr in abgelaufen:
                zeilen.append(f"    - {person.nachname}, {person.vorname} – {pr.datum.strftime('%d.%m.%Y')}")

        if warnungen:
            zeilen.append("  WARNUNG:")
            for person, pr in warnungen:
                tage = (pr.datum - heute).days
                zeilen.append(f"    - {person.nachname}, {person.vorname} – {pr.datum.strftime('%d.%m.%Y')} (in {tage} Tagen)")

    body = effective_template.format(
        datum=heute.strftime("%d.%m.%Y"),
        zusammenfassung="\n".join(zeilen),
        anzahl_personen=len(persons),
        anzahl_abgelaufen=anzahl_abgelaufen,
        anzahl_warnung=anzahl_warnung,
    )
    return {
        "to": zusammenfassung_an,
        "subject": effective_betreff,
        "body": body,
    }


DEFAULT_VERIFIKATIONS_BETREFF = "Bitte bestätigen Sie Ihre E-Mail-Adresse"
DEFAULT_VERIFIKATIONS_TEMPLATE = (
    "Hallo {vorname} {nachname},\n\n"
    "wir möchten sicherstellen, dass Ihre E-Mail-Adresse in unserem System korrekt hinterlegt ist.\n\n"
    "Bitte antworten Sie kurz auf diese E-Mail, um zu bestätigen, dass die Adresse erreichbar ist.\n\n"
    "Vielen Dank!\n\n"
    "Mit freundlichen Grüßen\n"
    "Ihre Feuerwehr"
)


def send_verifikationsmail(
    smtp_config: dict,
    to_addr: str,
    vorname: str,
    nachname: str,
    *,
    betreff: Optional[str] = None,
    template: Optional[str] = None,
    imap_connection=None,
    sent_ordner: Optional[str] = None,
) -> str:
    """Sendet eine Verifikationsmail und gibt die Message-ID zurück."""
    effective_betreff = betreff or DEFAULT_VERIFIKATIONS_BETREFF
    effective_template = template or DEFAULT_VERIFIKATIONS_TEMPLATE
    body = effective_template.format(vorname=vorname, nachname=nachname)
    from_addr = smtp_config.get("from_addr") or SMTP_FROM

    mime = MIMEMultipart()
    msg_id = email.utils.make_msgid()
    mime["Message-ID"] = msg_id
    mime["From"] = from_addr
    mime["To"] = to_addr
    mime["Subject"] = effective_betreff
    mime.attach(MIMEText(body, "plain", "utf-8"))

    _smtp_connect_and_send(smtp_config, from_addr, [to_addr], mime)
    _append_to_sent(imap_connection, mime, sent_ordner)

    return msg_id


def send_task_antwort(
    smtp_config: dict,
    to_addr: str,
    betreff: str,
    text: str,
    *,
    in_reply_to: Optional[str] = None,
    imap_connection=None,
    sent_ordner: Optional[str] = None,
) -> str:
    """Sendet eine Antwort auf einen Task und gibt die neue Message-ID zurück.

    Setzt In-Reply-To/References nur, wenn `in_reply_to` eine echte Message-ID ist
    (kein interner hash:-Fallback ohne Message-ID der Ursprungsmail).
    """
    from_addr = smtp_config.get("from_addr") or SMTP_FROM

    mime = MIMEMultipart()
    msg_id = email.utils.make_msgid()
    mime["Message-ID"] = msg_id
    mime["From"] = from_addr
    mime["To"] = to_addr
    mime["Subject"] = betreff
    if in_reply_to and not in_reply_to.startswith("hash:"):
        mime["In-Reply-To"] = in_reply_to
        mime["References"] = in_reply_to
    mime.attach(MIMEText(text, "plain", "utf-8"))

    _smtp_connect_and_send(smtp_config, from_addr, [to_addr], mime)
    _append_to_sent(imap_connection, mime, sent_ordner)

    return msg_id


def send_simple_mail(smtp_config: dict, to_addrs: list, subject: str, body: str) -> None:
    if not to_addrs:
        return
    _send({"to": to_addrs, "subject": subject, "body": body}, smtp_config)


def send_summary(
    persons: List[Person],
    *,
    dry_run: bool = False,
    smtp_config: Optional[dict] = None,
    zusammenfassung_an: Optional[List[str]] = None,
    zusammenfassung_betreff: Optional[str] = None,
    zusammenfassung_template: Optional[str] = None,
    typ_reihenfolge: Optional[List[str]] = None,
    imap_connection=None,
    sent_ordner: Optional[str] = None,
):
    effective_zusammenfassung_an = zusammenfassung_an if zusammenfassung_an is not None else ZUSAMMENFASSUNG_AN
    if not effective_zusammenfassung_an:
        return

    effective_smtp = smtp_config or {}
    msg = _build_zusammenfassung(
        persons,
        effective_zusammenfassung_an,
        template=zusammenfassung_template,
        betreff=zusammenfassung_betreff,
        typ_reihenfolge=typ_reihenfolge,
    )

    if dry_run:
        print("\n" + "=" * 60)
        print(f"ZUSAMMENFASSUNG AN: {', '.join(msg['to'])}")
        print(f"BETREFF: {msg['subject']}")
        print("-" * 60)
        print(msg["body"])
    else:
        _send(msg, effective_smtp, imap_connection=imap_connection, sent_ordner=sent_ordner)
        print(f"Zusammenfassung gesendet an {', '.join(msg['to'])}")


def send_notifications(
    persons: List[Person],
    *,
    dry_run: bool = False,
    smtp_config: Optional[dict] = None,
    kommandanten_cc: Optional[List[str]] = None,
    email_betreff: Optional[str] = None,
    email_template: Optional[str] = None,
    imap_connection=None,
    sent_ordner: Optional[str] = None,
) -> int:
    if not persons:
        print("Keine Personen mit Handlungsbedarf gefunden.")
        return 0

    effective_smtp = smtp_config or {}
    effective_cc = kommandanten_cc if kommandanten_cc is not None else KOMMANDANTEN_CC
    template = email_template if email_template is not None else _load_template()
    betreff = email_betreff if email_betreff is not None else DEFAULT_EMAIL_BETREFF

    for person in persons:
        msg = _build_message(person, template, effective_cc, betreff)

        if dry_run:
            print("\n" + "=" * 60)
            print(f"AN:      {msg['to']}")
            if msg["cc"]:
                print(f"CC:      {', '.join(msg['cc'])}")
            print(f"BETREFF: {msg['subject']}")
            print("-" * 60)
            print(msg["body"])
        else:
            _send(msg, effective_smtp, imap_connection=imap_connection, sent_ordner=sent_ordner)
            cc_info = f" (CC: {', '.join(msg['cc'])})" if msg["cc"] else ""
            print(f"Gesendet an {msg['to']}{cc_info}")

    return len(persons)
