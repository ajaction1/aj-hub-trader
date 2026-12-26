"""Vergleicht mehrere Handelsregeln mit alten Kursen (nur lesen, keine Nachrichten, keine Orders).

Aufruf: python werkzeuge/regel_vergleich.py [config.toml]
"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trader.config import load_config  # noqa: E402
from trader.data import Kursquelle  # noqa: E402
from trader.strategy import kurztrend  # noqa: E402

def sma(f, s):
    return lambda p: (p.rolling(f).mean() > p.rolling(s).mean()).astype(int)

def zustand(p, rein, raus):
    st, out = 0, []
    for a, b in zip(rein, raus):
        st = 1 if a else 0 if b else st
        out.append(st)
    return pd.Series(out, index=p.index)

def kurs200(p):  # Kurs 3 % ueber/unter der 200-Tage-Linie
    m = p.rolling(200).mean()
    return zustand(p, p > m * 1.03, p < m * 0.97)

def ausbruch(p):  # dieselbe Regel, die der Bot als Kurztrend meldet
    return kurztrend(p).astype(int)

REGELN = {"50/200": sma(50, 200), "50/100": sma(50, 100), "20/100": sma(20, 100), "20/50": sma(20, 50),
          "10/50": sma(10, 50), "Kurs/200": kurs200, "Kurztrend": ausbruch}

def lauf(p, regel, fee, a, b):
    pos = regel(p).shift(1).fillna(0).iloc[a:b]      # Signal vom Vortag
    r = p.pct_change().fillna(0).iloc[a:b]
    w = pos.diff().abs(); w.iloc[0] = pos.iloc[0]
    eq = ((1 + pos * r) * (1 - w * fee / 100)).cumprod()
    return eq.iloc[-1] - 1, (eq / eq.cummax().clip(lower=1) - 1).min(), int(w.sum())

def halten(p, a, b):
    eq = (1 + p.pct_change().fillna(0).iloc[a:b]).cumprod()
    return eq.iloc[-1] - 1, (eq / eq.cummax().clip(lower=1) - 1).min()

def main(cfg, quelle):
    z, alarme = [], []
    for sym in [*cfg.watchlist, *cfg.watch_only]:
        try:
            p = quelle(sym, "5y" if "." in sym else "max").astype(float)
        except Exception as e:
            print(sym, "FEHLER", e); continue
        n = len(p)
        if n < 400:
            print(sym, "zu kurz:", n); continue
        art = "eigene" if sym in cfg.watch_only else "liste"
        m = (200 + n) // 2
        for name, a, b in (("gesamt", 200, n), ("1.Haelfte", 200, m), ("2.Haelfte", m, n)):
            h, hd = halten(p, a, b)
            aus = f"{sym} {name} ab {p.index[a].date()}: Halten {h*100:+.0f}% ({hd*100:.0f}%)"
            for rn, regel in REGELN.items():
                r, d, t = lauf(p, regel, 0.25, a, b)
                r2 = lauf(p, regel, 2.0, a, b)[0]
                aus += f" | {rn} {r*100:+.0f}% ({d*100:.0f}%) {t}T, 2%-Gebuehr {r2*100:+.0f}%"
                z.append(dict(art=art, zeitraum=name, regel=rn, ret=r, dd=d, teuer=r2, halten=h, hdd=hd,
                              trades_jahr=t / ((b - a) / 252), besser=float(r > h), weniger_dd=float(d > hd)))
            print(aus)
        # Alarm: Kurs faellt X % unter das Hoch der letzten 60 Tage (neu, vorher darueber)
        for x in (10, 15, 20, 25):
            unter = p < p.rolling(60).max() * (1 - x / 100)
            neu = unter & ~unter.shift(1, fill_value=False)
            nach = p.shift(-60) / p - 1
            alarme.append(dict(art=art, sym=sym, x=x, pro_jahr=neu.sum() / (n / 252),
                               danach60=nach[neu].median(), sonst60=nach.median()))
    d = pd.DataFrame(z)
    g = d.groupby(["art", "zeitraum", "regel"])
    print("\nMEDIAN je Gruppe; besser/weniger_dd = Anteil der Werte")
    print(g[["ret", "dd", "teuer", "halten", "hdd", "trades_jahr"]].median().join(g[["besser", "weniger_dd"]].mean()).round(2).to_string())
    print("\nRUECKGANG-ALARM je Wert")
    print(pd.DataFrame(alarme).round(2).to_string())

if __name__ == "__main__":
    cfg = load_config(sys.argv[1] if len(sys.argv) > 1 else "config.toml")
    main(cfg, Kursquelle(cfg.data_source, cfg.api_key, cfg.api_secret))
