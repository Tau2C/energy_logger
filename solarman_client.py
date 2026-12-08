"""Moduł integracji z chmurą inwertera SolarmanPV.

Umożliwia pobieranie danych raportów oraz parsowanie plików Excel i CSV
do zunifikowanego formatu DataFrame (timestamp, pv_power_w, pv_energy_kwh).
"""

from __future__ import annotations

import datetime
import os
from typing import Optional
import pandas as pd
import requests

SOLARMAN_STATION_EXPORT_URL = "https://home.solarmanpv.com/maintain-s/station/report/export/3124934"
SOLARMAN_DEVICE_EXPORT_URL = "https://home.solarmanpv.com/device-s/report/export"
SOLARMAN_PARAMS_URL = "https://home.solarmanpv.com/device-s/report/device-params"


class SolarmanClient:
    """Klient API platformy SolarmanPV."""

    def __init__(self, token: Optional[str] = None):
        self.token = token
        self.session = requests.Session()
        self.headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:157.0) Gecko/20100101 Firefox/157.0",
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": "https://home.solarmanpv.com",
            "Referer": "https://home.solarmanpv.com/plant/infos/exportdata",
        }
        if token:
            self.headers["Authorization"] = f"Bearer {token}"

    def download_station_month(self, start_date: str, end_date: str, output_path: str) -> str:
        """Pobiera raport miesięczny stacji w formacie Excel."""
        payload = {
            "timeType": "1",
            "startTime": start_date,
            "endTime": end_date,
            "reportFields": [
                {"name": "Nazwa instalacji", "storageName": "NAME"},
                {"name": "Zaktualizowany czas", "storageName": "COLLECTION_TIME"},
                {"name": "Strefa czasowa", "storageName": "TIMEZONE"},
                {"name": "Moc produkcyjna(W)", "storageName": "GENERATE_POWER"},
            ],
        }
        resp = self.session.post(SOLARMAN_STATION_EXPORT_URL, headers=self.headers, json=payload, timeout=30)
        resp.raise_for_status()
        with open(output_path, "wb") as f:
            f.write(resp.content)
        return output_path

    @staticmethod
    def load_pv_file(filepath: str) -> pd.DataFrame:
        """Wczytuje plik lub folder z plikami Excel/CSV ze Solarmana i normalizuje kolumny."""
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Nie znaleziono pliku lub folderu: {filepath}")

        if os.path.isdir(filepath):
            # Sprawdzenie czy istnieje skompilowany plik 15min
            prebuilt = os.path.join(filepath, "pv_cleaned_15min.csv")
            if os.path.exists(prebuilt):
                df = pd.read_csv(prebuilt)
                df["timestamp"] = pd.to_datetime(df["timestamp"])
                return df[["timestamp", "pv_power_w", "pv_energy_kwh"]].sort_values("timestamp").reset_index(drop=True)

            import glob
            files = sorted(glob.glob(os.path.join(filepath, "*.xlsx")) + glob.glob(os.path.join(filepath, "*.csv")))
            dfs = []
            for f in files:
                if os.path.getsize(f) > 3600:
                    try:
                        dfs.append(SolarmanClient.load_pv_file(f))
                    except Exception:
                        pass
            if not dfs:
                raise ValueError(f"W folderze {filepath} nie znaleziono poprawnych raportów PV.")
            combined = pd.concat(dfs, ignore_index=True).drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
            return combined

        if filepath.endswith(".xlsx") or filepath.endswith(".xls"):
            df = pd.read_excel(filepath)
        else:
            df = pd.read_csv(filepath)

        # Normalizacja nazw kolumn (Solarman potrafi wstawiać twarde spacje \xa0)
        df.columns = [" ".join(str(c).replace("\xa0", " ").split()) for c in df.columns]

        # Znalezienie kolumny z czasem
        time_col = None
        for col in ["Zaktualizowany czas", "COLLECTION_TIME", "timestamp", "Czas", "Czas systemu"]:
            if col in df.columns:
                time_col = col
                break
        if time_col is None:
            raise ValueError(f"Brak kolumny z czasem w pliku {filepath}. Dostępne: {list(df.columns)}")

        # Znalezienie kolumny z mocą
        power_col = None
        for col in [
            "Moc produkcyjna(W)",
            "Total Power Generation(W)",
            "Total AC Output Power(W)",
            "GENERATE_POWER",
            "pv_power_w",
        ]:
            if col in df.columns:
                power_col = col
                break

        df["timestamp"] = pd.to_datetime(df[time_col])
        df = df.sort_values("timestamp").reset_index(drop=True)

        if power_col is not None:
            df["pv_power_w"] = pd.to_numeric(df[power_col], errors="coerce").fillna(0.0)
            # Korekta anomalii telemetrycznych Solarman (błędne mnożenie x100, np. 205600 W)
            df.loc[df["pv_power_w"] > 50000.0, "pv_power_w"] /= 100.0
            # Ograniczenie do maksymalnej mocy inwertera (instalacja 3.65 kW)
            df["pv_power_w"] = df["pv_power_w"].clip(lower=0.0, upper=4200.0)
        else:
            df["pv_power_w"] = 0.0

        # Wyznaczenie energii przyrostowej w kWh (całkowanie mocy w czasie)
        dt_hours = df["timestamp"].diff().dt.total_seconds().fillna(300) / 3600.0
        # Ograniczenie anomalii w krokach czasowych
        dt_hours = dt_hours.clip(lower=0.0, upper=1.0)
        df["pv_energy_kwh"] = (df["pv_power_w"] * dt_hours) / 1000.0
        df["pv_energy_kwh"] = df["pv_energy_kwh"].clip(lower=0.0, upper=1.5)

        return df[["timestamp", "pv_power_w", "pv_energy_kwh"]]
