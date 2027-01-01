# AJ Hub Trader

Python-Bot: prüft werktags Kurse, schickt Signale per ntfy und handelt auf Wunsch mit Spielgeld (Alpaca). Keine Oberfläche. Details: `README.md`.

## Befehle
```bash
# Tests (ohne venv)
uv run --no-project --with pytest --with-requirements requirements.txt python -m pytest -q -p no:cacheprovider
python run.py status | backtest | bestand     # Einstellungen aus config.toml
```

## Regeln
- **Nie echtes Geld:** `paper=True` in `trader/paper.py` ist fest eingebaut und bleibt so.
- `[beobachten]`-Werte und die Kurztrend-Regel melden nur, sie handeln nie.
- `run.py check`, `startkauf` und `testnachricht` nicht zum Testen starten: Sie verschicken Nachrichten oder lösen Spielgeld-Orders aus. `startkauf --nur-zeigen` zeigt nur an.
- `config.toml` (Schlüssel, ntfy-Thema) und `state.json` nie committen oder ausgeben. Neue Einstellungen auch in `config.example.toml` eintragen.

## Aufbau
`run.py` Befehle · `trader/strategy.py` Regeln · `data.py` Kurse (Alpaca, Ersatz Yahoo) · `paper.py` Spielgeld · `bestand.py` echter Bestand, nur Rechnung · `notify.py` ntfy

## Server
Container 102. Neuen Stand nach `~/trader-src` legen, dann `bash ~/trader-update.sh` (Quelle: Repo `server-skripte/trader/`). Kein `git pull` eingerichtet.
