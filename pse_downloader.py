"""Wsadowy pobieracz wszystkich stawek RCE (Rynkowa Cena Energii) z API PSE.

Pobiera dane 15-minutowe od wprowadzenia RCE (czerwiec 2024) do października 2026,
uzupełnia okres wcześniejszy (grudzień 2023 - czerwiec 2024) oficjalnymi stawkami RCEm,
zapisuje pliki cache_pse/rce_YYYY-MM-DD.json oraz zbiorczy cache_pse/rce_full.csv.
"""

from __future__ import annotations

import calendar
import datetime
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Tuple
import pandas as pd
import requests

PSE_API_URL = "https://api.raporty.pse.pl/api/rce-pln"
CACHE_DIR = "cache_pse"

def fetch_official_rcem_table() -> Dict[str, float]:
    """Pobiera oficjalne miesięczne ceny energii RCEm PSE z publicznego rejestru."""
    cpath = os.path.join(CACHE_DIR, "rcem_monthly.json")
    if os.path.exists(cpath):
        try:
            with open(cpath, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    url = "https://raw.githubusercontent.com/JakubMazur/pse-rcem/main/rcem.json"
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    data = resp.json()

    rcem_dict: Dict[str, float] = {}
    for entry in data:
        y = entry["year"]
        m = entry["month"]
        val = entry["value"]
        if entry.get("corrections"):
            val = entry["corrections"][-1]["value"]
        rcem_dict[f"{y:04d}-{m:02d}"] = float(val)

    with open(cpath, "w", encoding="utf-8") as f:
        json.dump(rcem_dict, f, ensure_ascii=False, indent=2)

    return rcem_dict


def get_month_ranges(start_year: int, start_month: int, end_year: int, end_month: int) -> List[Tuple[str, str, str]]:
    """Generuje listę (etykieta_miesiąca, data_poczatek, data_koniec)."""
    ranges = []
    y = start_year
    m = start_month
    while (y < end_year) or (y == end_year and m <= end_month):
        _, last_day = calendar.monthrange(y, m)
        ym_str = f"{y:04d}-{m:02d}"
        s_date = f"{ym_str}-01"
        e_date = f"{ym_str}-{last_day:02d}"
        # Zawężenie dla czerwca 2024 (RCE 15min startuje od 14.06)
        if ym_str == "2024-06":
            s_date = "2024-06-14"
        ranges.append((ym_str, s_date, e_date))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return ranges


def fetch_month_rce(args: Tuple[str, str, str]) -> List[dict]:
    """Pobiera wszystkie rekordy RCE dla danego miesiąca z użyciem stronicowania nextLink."""
    ym_str, start_d, end_d = args
    session = requests.Session()
    items = []
    url = PSE_API_URL
    params = {"$filter": f"business_date ge '{start_d}' and business_date le '{end_d}'"}

    t0 = time.time()
    try:
        while url:
            resp = session.get(url, params=params, timeout=20)
            if resp.status_code != 200:
                print(f"[{ym_str}] Błąd HTTP {resp.status_code}")
                break
            data = resp.json()
            batch = data.get("value", [])
            items.extend(batch)
            url = data.get("nextLink")
            params = None  # Parametry są już zawarte w nextLink
        print(f"[{ym_str}] Pobrano {len(items):4d} rekordów w {time.time() - t0:.1f}s")
    except Exception as e:
        print(f"[{ym_str}] Wyjątek: {e}")
    return items


def save_to_daily_cache_and_csv(all_records: List[dict]) -> pd.DataFrame:
    """Rozdziela rekordy do plików dziennych JSON i zapisuje zbiorczy CSV."""
    os.makedirs(CACHE_DIR, exist_ok=True)

    by_date: Dict[str, List[dict]] = {}
    for r in all_records:
        bd = r.get("business_date")
        if bd:
            by_date.setdefault(bd, []).append(r)

    for bd, recs in by_date.items():
        cpath = os.path.join(CACHE_DIR, f"rce_{bd}.json")
        with open(cpath, "w", encoding="utf-8") as f:
            json.dump(recs, f, ensure_ascii=False, indent=2)

    import re
    rows = []
    for r in all_records:
        dtime = r.get("dtime")
        rce_mwh = r.get("rce_pln")
        bd = r.get("business_date")
        if dtime and rce_mwh is not None:
            clean_dt = re.sub(r"(\d{2})[a-zA-Z]:", r"\1:", dtime)
            price_mwh = float(rce_mwh)
            price_kwh = price_mwh / 1000.0
            rows.append({
                "timestamp": clean_dt,
                "rce_price_pln_kwh": price_kwh,
                "rce_price_pln_mwh": price_mwh,
                "business_date": bd,
            })

    # Uzupełnienie okresu sprzed 2024-06-14 oficjalnymi stawkami RCEm (od 2023-01-01)
    rcem_map = fetch_official_rcem_table()
    pre_start = pd.Timestamp("2023-01-01 00:00:00")
    pre_end = pd.Timestamp("2024-06-13 23:45:00")
    pre_grid = pd.date_range(pre_start, pre_end, freq="15min")

    for ts in pre_grid:
        ym = ts.strftime("%Y-%m")
        price_mwh = rcem_map.get(ym, 350.0)
        rows.append({
            "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
            "rce_price_pln_kwh": price_mwh / 1000.0,
            "rce_price_pln_mwh": price_mwh,
            "business_date": ts.strftime("%Y-%m-%d"),
        })

    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp").drop_duplicates(subset=["timestamp"]).reset_index(drop=True)

    csv_path = os.path.join(CACHE_DIR, "rce_full.csv")
    df.to_csv(csv_path, index=False)
    print(f"\nZapisano zbiorczą bazę cen RCE do: {csv_path}")
    print(f"Liczba wierszy: {len(df):,}")
    print(f"Zakres: {df['timestamp'].min()} do {df['timestamp'].max()}")
    print(f"Średnia cena RCE: {df['rce_price_pln_mwh'].mean():.2f} zł/MWh ({df['rce_price_pln_kwh'].mean():.4f} zł/kWh)")
    return df


def download_all_pse_rce() -> pd.DataFrame:
    """Pobiera pełen zakres cen PSE RCE i zapisuje do bazy."""
    print("Rozpoczynanie pobierania cen RCE z PSE API (2024-06 do 2026-10)...")
    month_ranges = get_month_ranges(2024, 6, 2026, 10)
    print(f"Liczba miesięcy do pobrania: {len(month_ranges)}")

    all_records = []
    with ThreadPoolExecutor(max_workers=3) as executor:
        for month_records in executor.map(fetch_month_rce, month_ranges):
            all_records.extend(month_records)

    print(f"\nPobrano łącznie {len(all_records):,} 15-minutowych kwotowań cen z PSE.")
    return save_to_daily_cache_and_csv(all_records)


if __name__ == "__main__":
    download_all_pse_rce()
