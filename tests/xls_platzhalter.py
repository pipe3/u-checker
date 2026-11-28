"""Erzeugt minimale XLS-Dateien im Spaltenlayout des MP-Feuer-Exports – nur mit Platzhalterdaten.

Geschrieben wird das einfache BIFF2-Format (ein Arbeitsblatt, ohne OLE-Container),
das xlrd direkt liest. So können Tests den echten Lesepfad nutzen statt xlrd zu mocken.
"""
import struct
from datetime import date
from pathlib import Path
from typing import List, Optional

from u_checker.checker import (
    COL_BESCHREIBUNG, COL_EI_ANZEIGEN, COL_EMAIL, COL_GUELTIG_BIS,
    COL_NACHNAME, COL_OK, COL_PERS_NR, COL_TYP, COL_VORNAME,
)

_NCOLS = COL_EI_ANZEIGEN + 1


def _rec(opcode: int, data: bytes = b"") -> bytes:
    return struct.pack("<HH", opcode, len(data)) + data


def _excel_serial(d: date) -> float:
    return float((d - date(1899, 12, 30)).days)


def zeile(
    typ: str,
    faellig: date,
    pers_nr: str,
    vorname: str = "Max",
    nachname: str = "Mustermann",
    *,
    email: Optional[str] = "",
    beschreibung: Optional[str] = None,
    ok: str = "Nein",
    ei: str = "Ja",
) -> list:
    """Eine Exportzeile. `email=""` erzeugt eine Platzhalter-Adresse, `email=None` lässt sie leer."""
    r: list = [""] * _NCOLS
    r[COL_TYP] = typ
    r[COL_BESCHREIBUNG] = beschreibung if beschreibung is not None else f"{typ}-Beispiel"
    r[COL_GUELTIG_BIS] = _excel_serial(faellig)
    r[COL_OK] = ok
    r[COL_PERS_NR] = pers_nr
    r[COL_VORNAME] = vorname
    r[COL_NACHNAME] = nachname
    r[COL_EMAIL] = f"person{pers_nr}@example.com" if email == "" else (email or "")
    r[COL_EI_ANZEIGEN] = ei
    return r


def schreibe_xls(path: Path, zeilen: List[list]) -> Path:
    out = [
        _rec(0x0009, struct.pack("<HH", 0x0002, 0x0010)),  # BOF, BIFF2-Arbeitsblatt
        _rec(0x0042, struct.pack("<H", 1252)),              # CODEPAGE Windows-1252
    ]
    kopf = [f"Spalte{i}" for i in range(_NCOLS)]
    for r, werte in enumerate([kopf] + zeilen):
        for c, wert in enumerate(werte):
            if wert == "" or wert is None:
                continue
            if isinstance(wert, float):
                out.append(_rec(0x0003, struct.pack("<HH3sd", r, c, b"\0\0\0", wert)))
            else:
                raw = str(wert).encode("cp1252")[:255]
                out.append(_rec(0x0004, struct.pack("<HH3sB", r, c, b"\0\0\0", len(raw)) + raw))
    out.append(_rec(0x000A))  # EOF
    path.write_bytes(b"".join(out))
    return path
