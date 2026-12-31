# AJ Hub Trader

Ein Bot, der jeden Handelstag eine Liste von Aktien und ETFs prüft und dir bei
**Kauf- oder Verkaufssignalen eine Push-Nachricht aufs Handy** schickt.
Auf Wunsch handelt er die Signale zusätzlich mit **Spielgeld** (Alpaca-Papierkonto),
damit du siehst, wie sich die Strategie in der Praxis schlägt.

> **Wichtig:** Der Bot handelt nie mit echtem Geld. Das Spielgeld-Modul ist fest
> auf das Papierkonto eingestellt. Echte Orders gibst du selbst in der ING-App auf.
> Die Signale sind automatisch erzeugt und keine Anlageberatung.

## Strategie

Gleitende Durchschnitte (SMA 50/200):

- **KAUFEN**, wenn der 50-Tage-Durchschnitt über den 200-Tage-Durchschnitt steigt
- **VERKAUFEN**, wenn er wieder darunter fällt

Die Strategie ist einfach und bekannt. Meist bringt sie weniger Rendite als
Kaufen & Halten, kann aber große Abstürze teilweise vermeiden. Der Backtest zeigt
dir das für jeden Wert.

## Eigene Werte nur beobachten

Unter `[beobachten]` in `config.toml` stehen Werte, für die du nur Signale bekommen willst.
Der Bot handelt sie nie, auch nicht mit Spielgeld. Kürzel sind die von Yahoo, für Xetra mit
Endung `.DE`, für US-Werte ohne Endung. Kommt ein Wert dazu, meldet der nächste Lauf einmal „Neu beobachtet“. Werte mit
weniger als 201 Handelstagen sind noch zu neu für ein Signal und steigen später von selbst ein.

Mit `stueck` und `kaufkurs` (Durchschnitt in Euro) hinterlegst du deinen echten Bestand:

- `python run.py bestand` zeigt Wert und Gewinn/Verlust je Wert und gesamt.
- Bei einem Signal steht dein Bestand mit in der Nachricht.
- Der Tagesbericht nennt nur die Prozent seit Kauf, keine Beträge.
- Kurse in Dollar (USD, CAD, AUD) rechnet der Bot mit dem Tageskurs in Euro um. Der Kaufkurs steht immer in Euro.

Mit `kurztrend_hinweis = true` unter `[strategie]` kommt für diese Werte eine schnellere Zusatzregel dazu:
nach oben beim höchsten Schlusskurs seit 55 Handelstagen, nach unten beim tiefsten seit 20. Sie meldet
sich öfter als 50/200, liegt öfter daneben und handelt nie. `python werkzeuge/regel_vergleich.py`
vergleicht mehrere Regeln mit alten Kursen.

Der Bestand ändert sich nicht von selbst: Nach echten Käufen oder Verkäufen musst du ihn anpassen.

## Woher die Kurse kommen

Tägliche Schlusskurse (bereinigt um Splits und Dividenden), bei jedem Lauf frisch:

- **Alpaca** (offizielle Marktdaten-Schnittstelle), sobald in `[spielgeld]` Schlüssel stehen.
  Der Gratis-Zugang reicht; die Schlüssel werden auch genutzt, wenn der Spielgeld-Handel aus ist.
- **Yahoo Finance** als Ersatz: für Werte, die Alpaca nicht kennt (z. B. `EUNL.DE`), oder wenn
  Alpaca nicht antwortet. Wechselt ein Wert die Quelle, kommt einmal eine Nachricht.

Einstellbar in `config.toml` unter `[daten]` mit `quelle = "auto" | "alpaca" | "yahoo"`.
`python run.py status` zeigt je Wert, woher die Kurse kamen.

## Einrichtung auf dem Server (server.ajaction.cloud)

Du brauchst Python 3.11 oder neuer.

```bash
# 1. Ordner auf den Server kopieren, dann:
cd aj-hub-trader
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Einstellungen anlegen
cp config.example.toml config.toml
nano config.toml
```

### Nachrichten aufs Handy (ntfy)

1. Lade die App **ntfy** auf dein Handy (kostenlos, für Android und iPhone).
2. Tippe auf „+“ und abonniere ein Thema mit einem schwer zu erratenden Namen,
   z. B. `ajhub-trader-x7k29q`. Jeder, der den Namen kennt, kann mitlesen.
3. Trage genau diesen Namen in `config.toml` bei `ntfy_thema` ein.
4. Teste die Verbindung: `python run.py testnachricht`

### Spielgeld-Konto (optional)

1. Lege unter https://alpaca.markets kostenlos ein Konto an. Für das
   Papierkonto ist keine Einzahlung nötig.
2. Wechsle im Dashboard zu **Paper Trading** und erzeuge unter **API Keys** einen
   Schlüssel.
3. Trage `api_key` und `api_secret` in `config.toml` ein und setze `aktiv = true`.

Ohne Spielgeld-Konto funktioniert der Bot trotzdem und schickt dir nur die Signale.

Orders laufen abends nach Börsenschluss auf und werden am nächsten Handelstag zur
Eröffnung ausgeführt. Der Bot merkt sich jede Order (in `state.json`) und meldet beim
nächsten Lauf „Spielgeld: Order ausgeführt“ mit Stückzahl, Kurs und Uhrzeit, oder als
Problem, wenn sie abgelehnt, storniert oder nach 10 Tagen immer noch offen ist.

Gekauft wird nur beim Wechsel von „draußen“ auf „investiert“. Werte, die schon beim
Start auf „investiert“ stehen, kauft `python run.py startkauf` einmal nach (je bis
`max_betrag_pro_kauf`). Mit `--nur-zeigen` siehst du vorher, was gekauft würde. Der Befehl
kauft nichts doppelt: Werte im Depot oder mit offener Kauf-Order werden übersprungen.

## Benutzung

```bash
python run.py backtest       # Wie hätte die Strategie die letzten Jahre abgeschnitten?
python run.py status         # Aktueller Stand aller Werte
python run.py check          # Täglicher Lauf (Signale + Nachricht + Spielgeld)
python run.py bestand        # Wert und Gewinn/Verlust deines echten Bestands
python run.py testnachricht  # Testnachricht aufs Handy
python run.py startkauf      # Einmalig mit Spielgeld in die "investiert"-Werte einsteigen
```

Beim **ersten** `check` merkt sich der Bot nur den Ausgangsstand und meldet ihn.
Danach meldet er sich nur, wenn sich bei einem Wert etwas ändert. Fällt ein Lauf
aus, geht kein Signal verloren.

## Daytrading-Backtest

`werkzeuge/daytrading_backtest.py` prüft mit alten Minutenkursen, ob eine einfache Daytrading-Regel
nach Kosten etwas übrig lässt. Es rechnet nur: keine Orders, keine Nachrichten, und der tägliche
Bot bleibt unberührt.

Regel (höchstens ein Trade je Tag und Wert, nur auf steigende Kurse):

- Die Spanne ist das Hoch und Tief der ersten 30 Handelsminuten.
- **Kaufen**, wenn danach eine Minute über dem Hoch schließt, zum Kurs der nächsten Minute.
- **Verkaufen** am Tief der Spanne (Stop-Loss), sonst 5 Minuten vor Börsenschluss.

```bash
python werkzeuge/daytrading_backtest.py                     # SPY und QQQ, 5 Jahre
python werkzeuge/daytrading_backtest.py --zeitraum 1y --werte AAPL --kosten 0.05
```

Nötig sind die Alpaca-Schlüssel in `[spielgeld]`, der Gratis-Zugang reicht. `--kosten` steht für Spread
und Slippage je Kauf und je Verkauf in Prozent (Standard 0,02). Der erste Lauf lädt die Kurse und dauert
länger, danach liegen fertige Monate in `minutendaten/`.

## Automatisch jeden Abend laufen lassen

Die US-Börse schließt um 22:00 Uhr deutscher Zeit. Mit einem Lauf um 22:30 Uhr
von Montag bis Freitag sind die Tageskurse dann fertig.

```bash
crontab -e
```

Füge diese Zeile ein und passe den Pfad an:

```
30 22 * * 1-5  cd /home/DEINNAME/aj-hub-trader && .venv/bin/python run.py check >> trader.log 2>&1
```

Achte darauf, dass dein Server auf die Zeitzone Europe/Berlin eingestellt ist
(`timedatectl`). Sonst musst du die Uhrzeit umrechnen.

## Dateien

| Datei | Inhalt |
|---|---|
| `run.py` | Startpunkt mit allen Befehlen |
| `config.toml` | Deine Einstellungen (geheim halten!) |
| `state.json` | Letzter Stand je Wert (legt der Bot selbst an) |
| `trader/strategy.py` | Die Handelsregeln |
| `trader/backtest.py` | Der Test mit historischen Kursen |
| `trader/bestand.py` | Rechnung zu deinem echten Bestand (kein Handel) |
| `trader/paper.py` | Der Spielgeld-Handel (nur Papierkonto) |
| `trader/notify.py` | Die Push-Nachrichten |
| `trader/daytrading.py` | Daytrading-Regel und Auswertung (nur Backtest) |
| `trader/minuten.py` | Minutenkurse von Alpaca (nur Backtest) |
| `werkzeuge/daytrading_backtest.py` | Startet den Daytrading-Backtest |
| `tests/` | Automatische Tests (`python -m pytest`) |
