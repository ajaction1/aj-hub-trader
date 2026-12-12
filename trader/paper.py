"""Spielgeld-Handel über ein Alpaca-Papierkonto.

Sicherheit: Dieses Modul verbindet sich AUSSCHLIESSLICH mit dem Papierkonto
(paper=True ist fest eingebaut). Echtes Geld kann darüber nicht gehandelt werden.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from .strategy import Signal

BERLIN = ZoneInfo("Europe/Berlin")
# Endzustände einer Order; alles andere gilt als noch offen
AUSGEFUEHRT = {"filled"}
NICHT_AUSGEFUEHRT = {"canceled", "expired", "rejected", "done_for_day", "stopped", "suspended"}


def _wert(x):
    """Enum -> Text ("OrderStatus.FILLED" -> "filled")."""
    return str(getattr(x, "value", x)).lower()


class PaperBroker:
    def __init__(self, api_key: str, api_secret: str, max_order_usd: float, max_positions: int):
        from alpaca.trading.client import TradingClient

        self.client = TradingClient(api_key, api_secret, paper=True)  # NUR Spielgeld
        self.max_order_usd = max_order_usd
        self.max_positions = max_positions
        self.neue_orders: list[dict] = []  # in diesem Lauf aufgegeben, für die spätere Meldung

    def positions(self) -> dict[str, float]:
        return {p.symbol: float(p.qty) for p in self.client.get_all_positions()}

    def cash(self) -> float:
        return float(self.client.get_account().cash)

    def _merken(self, order, symbol: str, seite: str) -> None:
        oid = getattr(order, "id", None)
        if oid:
            self.neue_orders.append({"id": str(oid), "symbol": symbol, "seite": seite,
                                     "aufgegeben": datetime.now(BERLIN).isoformat(timespec="minutes")})

    def act(self, signal: Signal) -> str | None:
        """Führt ein Signal mit Spielgeld aus. Gibt eine Beschreibung zurück oder None."""
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest

        held = self.positions()
        sym = signal.symbol

        if signal.action == "KAUFEN":
            if sym in held:
                return None
            if len(held) >= self.max_positions:
                return f"{sym}: Kauf übersprungen – schon {len(held)} Positionen (Grenze {self.max_positions})"
            amount = min(self.max_order_usd, self.cash())
            if amount < 1:
                return f"{sym}: Kauf übersprungen – kein Spielgeld mehr frei"
            order = self.client.submit_order(MarketOrderRequest(
                symbol=sym, notional=round(amount, 2),
                side=OrderSide.BUY, time_in_force=TimeInForce.DAY,
            ))
            self._merken(order, sym, "Kauf")
            return f"{sym}: Spielgeld-Kauf für {amount:.2f} USD aufgegeben"

        if signal.action == "VERKAUFEN" and sym in held:
            order = self.client.close_position(sym)
            self._merken(order, sym, "Verkauf")
            return f"{sym}: Spielgeld-Position ({held[sym]:g} Stück) wird verkauft"

        return None

    def order_stand(self, merk: dict) -> tuple[str, str | None]:
        """Fragt eine gemerkte Order ab.

        Rückgabe: ("ausgefuehrt" | "nicht_ausgefuehrt" | "offen", Text für die Nachricht oder None)
        """
        o = self.client.get_order_by_id(merk["id"])
        status = _wert(o.status)
        sym, seite = merk["symbol"], merk["seite"]
        menge = float(o.filled_qty or 0)
        preis = float(o.filled_avg_price or 0)
        if status in AUSGEFUEHRT:
            zeit = o.filled_at.astimezone(BERLIN).strftime("%d.%m. %H:%M") if o.filled_at else "?"
            return "ausgefuehrt", (f"{sym}: {seite} ausgeführt – {menge:g} Stück zu {preis:.2f} USD "
                                   f"= {menge * preis:.2f} USD ({zeit})")
        if status in NICHT_AUSGEFUEHRT:
            teil = f", nur {menge:g} Stück zu {preis:.2f} USD ausgeführt" if menge else ""
            return "nicht_ausgefuehrt", f"{sym}: Spielgeld-{seite} nicht ausgeführt (Status {status}{teil})"
        return "offen", None
