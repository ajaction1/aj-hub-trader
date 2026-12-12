"""Push-Nachrichten aufs Handy über ntfy (https://ntfy.sh)."""
from __future__ import annotations

import requests


def send(server: str, topic: str, message: str, title: str = "AJ Hub Trader",
         priority: str = "default", tags: str = "chart_with_upwards_trend") -> bool:
    if not topic:
        print("[Nachricht – kein ntfy-Thema eingestellt]\n" + message)
        return False
    try:
        r = requests.post(
            f"{server}/{topic}",
            data=message.encode("utf-8"),
            headers={"Title": title, "Priority": priority, "Tags": tags},
            timeout=15,
        )
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        print(f"Nachricht konnte nicht gesendet werden: {e}\n{message}")
        return False
