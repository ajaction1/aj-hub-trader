"""Eigener Bestand (echtes Depot) zu nur beobachteten Werten: reine Rechnung, kein Handel."""
from __future__ import annotations

from dataclasses import dataclass


# Yahoo-Endung -> Währung der Kurse; ohne Endung = US-Börse
WAEHRUNGEN = {"": "USD", "AX": "AUD", "CN": "CAD", "TO": "CAD", "V": "CAD",
              **dict.fromkeys(("DE", "F", "SG", "MU", "DU", "HM", "BE", "HA", "PA", "AS", "MI"), "EUR")}


def waehrung(symbol: str) -> str | None:
    """Währung der Yahoo-Kurse zu einem Kürzel, None = Börse unbekannt."""
    return WAEHRUNGEN.get(symbol.partition(".")[2])


@dataclass
class Bestand:
    stueck: float
    kaufkurs: float  # Euro je Stück, Durchschnitt

    @property
    def einsatz(self) -> float:
        return self.stueck * self.kaufkurs


def zahl(x: float, muster: str = ",.2f") -> str:
    """Deutsche Schreibweise: 1234.5 -> 1.234,50"""
    return format(x, muster).translate(str.maketrans(",.", ".,"))


def ergebnis(wert: float, einsatz: float) -> str:
    plus = wert - einsatz
    return f"Wert {zahl(wert)} €, {zahl(plus, '+,.2f')} € ({zahl(plus / einsatz * 100, '+,.1f')} %)"


def zeile(b: Bestand, kurs: float) -> str:
    return f"{zahl(b.stueck, ',.10g')} Stück, {ergebnis(b.stueck * kurs, b.einsatz)}"


def summe(bestand: dict[str, Bestand], kurse: dict[str, float]) -> tuple[float, float]:
    """(Wert, Einsatz) aller Bestände, für die ein Kurs da ist."""
    da = [(b, kurse[sym]) for sym, b in bestand.items() if sym in kurse]
    return sum(b.stueck * k for b, k in da), sum(b.einsatz for b, _ in da)
