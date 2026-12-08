"""Klient API PSE (Polskie Sieci Elektroenergetyczne).

Pobiera rynkowe ceny energii elektrycznej (RCE) ze strony api.raporty.pse.pl
z obsługą lokalnego cache'owania JSON i zabezpieczeniem przed nadmiernym odpytywaniem.
"""

from __future__ import annotations

import datetime
import json
import os
from typing import Dict, List, Optional
import requests


PSE_API_URL = "https://api.raporty.pse.pl/api/rce-pln"


class PseClient:
    """Obsługuje pobieranie i lokalne buforowanie stawek RCE z API PSE."""

    def __init__(self, cache_dir: str = "cache_pse", timeout: float = 6.0):
        self.cache_dir = cache_dir
        self.timeout = timeout
        os.makedirs(self.cache_dir, exist_ok=True)

    def _cache_path(self, date_str: str) -> str:
        return os.path.join(self.cache_dir, f"rce_{date_str}.json")

    def fetch_rce_for_date(self, date_str: str, allow_network: bool = True) -> List[Dict[str, any]]:
        """Pobiera dane RCE dla określonego dnia w formacie RRRR-MM-DD."""
        cpath = self._cache_path(date_str)
        if os.path.exists(cpath):
            try:
                with open(cpath, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass

        if not allow_network:
            return []

        params = {"$filter": f"business_date eq '{date_str}'"}
        try:
            resp = requests.get(PSE_API_URL, params=params, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json().get("value", [])
            with open(cpath, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return data
        except requests.RequestException:
            return []

    def fetch_rce_range(
        self,
        start_date: datetime.date,
        end_date: datetime.date,
        max_online_fetch_days: int = 45,
        allow_network: bool = True,
    ) -> Dict[str, float]:
        """Zwraca słownik {timestamp_str: cena_pln_kwh} dla podanego zakresu dat.

        Wczytuje plik zbiorczy cache_pse/rce_full.csv (jeśli istnieje), a brakujące
        nowsze dni dociąga z cache dziennego lub publicznego API PSE.
        """
        result: Dict[str, float] = {}
        csv_max_date: Optional[datetime.date] = None

        full_csv = os.path.join(self.cache_dir, "rce_full.csv")
        if os.path.exists(full_csv):
            try:
                import pandas as pd
                df_pse = pd.read_csv(full_csv)
                if not df_pse.empty and "timestamp" in df_pse.columns and "rce_price_pln_kwh" in df_pse.columns:
                    result = dict(zip(df_pse["timestamp"], df_pse["rce_price_pln_kwh"]))
                    max_ts_str = str(df_pse["timestamp"].max())[:10]
                    csv_max_date = datetime.date.fromisoformat(max_ts_str)
            except Exception:
                pass

        # Wyznacz zakres dni, których brakuje po rce_full.csv (lub cały zakres przy braku CSV)
        if csv_max_date is not None:
            fetch_start = max(start_date, csv_max_date + datetime.timedelta(days=1))
        else:
            fetch_start = start_date

        today = datetime.date.today()
        fetch_end = min(end_date, today)
        if fetch_start > fetch_end:
            return result

        new_records = self.fetch_missing_days(
            fetch_start,
            fetch_end,
            max_online_fetch_days=max_online_fetch_days,
            allow_network=allow_network,
        )
        result.update(new_records)
        return result

    def fetch_missing_days(
        self,
        start_date: datetime.date,
        end_date: datetime.date,
        max_online_fetch_days: int = 45,
        allow_network: bool = True,
    ) -> Dict[str, float]:
        """Pobiera stawki RCE dla zakresu dni z cache dziennego lub API PSE."""
        result: Dict[str, float] = {}
        if start_date > end_date:
            return result

        curr = start_date
        online_count = 0

        while curr <= end_date:
            d_str = curr.strftime("%Y-%m-%d")
            cpath = self._cache_path(d_str)

            if os.path.exists(cpath):
                records = self.fetch_rce_for_date(d_str, allow_network=False)
            elif allow_network and online_count < max_online_fetch_days:
                records = self.fetch_rce_for_date(d_str, allow_network=True)
                online_count += 1
            else:
                records = []

            for rec in records:
                dtime = rec.get("dtime")
                rce_mwh = rec.get("rce_pln")
                if dtime and rce_mwh is not None:
                    result[dtime] = float(rce_mwh) / 1000.0
            curr += datetime.timedelta(days=1)

        return result
