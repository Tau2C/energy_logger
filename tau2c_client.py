"""Klient API tau2c.top dla danych z licznika energii (MQTT -> HTTP JSON).

Pobiera szeregi czasowe z endpointu:
    GET https://api.tau2c.top/api/series?project=power[&since=<unix_ts>]

Obsługuje pełne pobranie bufora (ostatnie ~2 doby) do agregacji 15-minutowej
oraz przyrostowe odpytywanie na żywo przez parametr ``since``.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import requests

DEFAULT_TAU2C_BASE_URL = "https://api.tau2c.top"
DEFAULT_TAU2C_PROJECT = "power"

# Mapowanie nazw kanałów z API (pole "c") na kolumny aplikacji.
# Kanały energii w API są w kWh, a w aplikacji w Wh (mnożnik 1000.0).
ENERGY_CHANNEL_MAP: Dict[str, str] = {
    "Total_Energy_Import": "import_total_wh",
    "Total_Energy_Export": "export_total_wh",
    "Energy_Active_Import_L1": "import_l1_wh",
    "Energy_Active_Import_L2": "import_l2_wh",
    "Energy_Active_Import_L3": "import_l3_wh",
    "Energy_Active_Export_L1": "export_l1_wh",
    "Energy_Active_Export_L2": "export_l2_wh",
    "Energy_Active_Export_L3": "export_l3_wh",
}

INSTANT_CHANNEL_MAP: Dict[str, str] = {
    "Total_Power": "power_total_w",
    "Power_L1": "power_l1_w",
    "Power_L2": "power_l2_w",
    "Power_L3": "power_l3_w",
    "Voltage_L1": "voltage_l1_v",
    "Voltage_L2": "voltage_l2_v",
    "Voltage_L3": "voltage_l3_v",
    "Current_L1": "current_l1_a",
    "Current_L2": "current_l2_a",
    "Current_L3": "current_l3_a",
    "Power_Factor_L1": "power_factor_l1",
    "Power_Factor_L2": "power_factor_l2",
    "Power_Factor_L3": "power_factor_l3",
}

_TZ_SUFFIX_RE = re.compile(r"\s+[A-Z]{2,5}$")


def parse_api_timestamp(ts_str: str) -> pd.Timestamp:
    """Parsuje znacznik czasu API (np. '2026-12-08 16:56:14 CET') jako lokalny czas bez strefy."""
    cleaned = _TZ_SUFFIX_RE.sub("", str(ts_str).strip())
    return pd.to_datetime(cleaned)


class Tau2cApiClient:
    """Klient HTTP dla serwera szeregów czasowych api.tau2c.top."""

    def __init__(
        self,
        base_url: str = DEFAULT_TAU2C_BASE_URL,
        project: str = DEFAULT_TAU2C_PROJECT,
        device_id: Optional[str] = None,
        timeout: float = 15.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.project = project
        self.device_id = device_id
        self.timeout = timeout
        self.session = requests.Session()
        self.last_next_since: Optional[int] = None
        self._latest_values: Dict[str, float] = {}
        self._latest_timestamp: Optional[str] = None

    def fetch_raw_series(self, since: Optional[int] = None) -> Dict[str, Any]:
        """Pobiera surową odpowiedź JSON z endpointu /api/series."""
        url = f"{self.base_url}/api/series"
        params: Dict[str, Any] = {"project": self.project}
        if since is not None:
            params["since"] = int(since)

        resp = self.session.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        payload = resp.json()

        next_since = payload.get("next_since")
        if next_since is not None:
            self.last_next_since = int(next_since)
        return payload

    def series_to_meter_df(
        self,
        payload: Dict[str, Any],
        resample_rule: str = "15min",
    ) -> pd.DataFrame:
        """Konwertuje odpowiedź /api/series do ramki DataFrame kompatybilnej z meter_readings."""
        series_list: List[Dict[str, Any]] = payload.get("series", [])
        if not series_list:
            return pd.DataFrame()

        energy_series: Dict[str, pd.Series] = {}
        instant_series: Dict[str, pd.Series] = {}

        for item in series_list:
            if self.device_id and item.get("d") != self.device_id:
                continue

            channel = item.get("c", "")
            pts = item.get("pts", [])
            if not pts:
                continue

            is_energy = channel in ENERGY_CHANNEL_MAP
            is_instant = channel in INSTANT_CHANNEL_MAP
            if not is_energy and not is_instant:
                continue

            timestamps = [parse_api_timestamp(p[0]) for p in pts]
            values = [float(p[1]) for p in pts]
            unit = str(item.get("u") or "").lower()

            if is_energy:
                col_name = ENERGY_CHANNEL_MAP[channel]
                scale = 1000.0 if unit == "kwh" else 1.0
                s = pd.Series([v * scale for v in values], index=pd.DatetimeIndex(timestamps), name=col_name)
                s = s[~s.index.duplicated(keep="last")].sort_index()
                energy_series[col_name] = s
            else:
                col_name = INSTANT_CHANNEL_MAP[channel]
                s = pd.Series(values, index=pd.DatetimeIndex(timestamps), name=col_name)
                s = s[~s.index.duplicated(keep="last")].sort_index()
                instant_series[col_name] = s

        if not energy_series and not instant_series:
            return pd.DataFrame()

        frames: List[pd.Series] = []
        for col_name, s in energy_series.items():
            frames.append(s.resample(resample_rule).last().rename(col_name))
        for col_name, s in instant_series.items():
            frames.append(s.resample(resample_rule).mean().rename(col_name))

        df = pd.concat(frames, axis=1).sort_index()

        # Liczniki skumulowane zmieniają się rzadko (np. brak eksportu w nocy),
        # więc uzupełniamy brakujące przedziały ostatnią znaną wartością.
        for col_name in energy_series.keys():
            if col_name in df.columns:
                df[col_name] = df[col_name].ffill().bfill()

        # Fallback sum fazowych, jeśli brak kanału sumarycznego.
        if "import_total_wh" not in df.columns:
            l_cols = [c for c in ["import_l1_wh", "import_l2_wh", "import_l3_wh"] if c in df.columns]
            if l_cols:
                df["import_total_wh"] = df[l_cols].sum(axis=1)

        if "export_total_wh" not in df.columns:
            l_cols = [c for c in ["export_l1_wh", "export_l2_wh", "export_l3_wh"] if c in df.columns]
            if l_cols:
                df["export_total_wh"] = df[l_cols].sum(axis=1)

        if "power_total_w" not in df.columns:
            l_cols = [c for c in ["power_l1_w", "power_l2_w", "power_l3_w"] if c in df.columns]
            if l_cols:
                df["power_total_w"] = df[l_cols].sum(axis=1)

        # Upewnij się, że podstawowe kolumny istnieją.
        for col_name in [
            "import_total_wh",
            "export_total_wh",
            "power_total_w",
            "voltage_l1_v",
            "voltage_l2_v",
            "voltage_l3_v",
        ]:
            if col_name not in df.columns:
                df[col_name] = 0.0

        # Usuń puste przedziały bez pomiaru mocy i napięć (gdy inny czujnik miał starszy wpis).
        instant_present = [c for c in ["power_total_w", "voltage_l1_v", "voltage_l2_v", "voltage_l3_v"] if c in instant_series]
        if instant_present:
            df = df.dropna(subset=instant_present, how="all")

        df = df.reset_index().rename(columns={"index": "timestamp"})
        df["timestamp"] = pd.to_datetime(df["timestamp"])

        df["import_kwh"] = (df["import_total_wh"].diff().fillna(0.0) / 1000.0).clip(lower=0.0, upper=15.0)
        df["export_kwh"] = (df["export_total_wh"].diff().fillna(0.0) / 1000.0).clip(lower=0.0, upper=15.0)

        return df

    def fetch_meter_df(
        self,
        since: Optional[int] = None,
        resample_rule: str = "15min",
    ) -> Tuple[pd.DataFrame, Optional[int]]:
        """Pobiera dane z API i zwraca krotkę (DataFrame, next_since)."""
        payload = self.fetch_raw_series(since=since)
        df = self.series_to_meter_df(payload, resample_rule=resample_rule)
        return df, self.last_next_since

    def fetch_meter_and_live_dfs(
        self,
        since: Optional[int] = None,
        meter_rule: str = "15min",
        live_rule: str = "1min",
    ) -> Tuple[pd.DataFrame, pd.DataFrame, Optional[int]]:
        """Jednym żądaniem pobiera dane 15-min do bazy oraz 1-min na wykres na żywo."""
        payload = self.fetch_raw_series(since=since)
        df_meter = self.series_to_meter_df(payload, resample_rule=meter_rule)
        df_live = self.series_to_meter_df(payload, resample_rule=live_rule)
        return df_meter, df_live, self.last_next_since

    def fetch_latest_reading(self, incremental: bool = True) -> Optional[Dict[str, Any]]:
        """Pobiera najnowszy odczyt licznika w formacie zgodnym z EnergyMeterClient.

        Przy ``incremental=True`` używa zapamiętanego ``next_since`` z poprzedniego żądania,
        aby pobierać wyłącznie przyrostowe próbki.
        """
        since = self.last_next_since if incremental else None
        payload = self.fetch_raw_series(since=since)

        if payload.get("reset"):
            self._latest_values.clear()

        updated = False
        newest_ts: Optional[pd.Timestamp] = None

        for item in payload.get("series", []):
            if self.device_id and item.get("d") != self.device_id:
                continue

            channel = item.get("c", "")
            pts = item.get("pts", [])
            if not pts:
                continue

            last_ts_raw, last_val_raw = pts[-1]
            val = float(last_val_raw)
            unit = str(item.get("u") or "").lower()

            if channel in ENERGY_CHANNEL_MAP:
                col_name = ENERGY_CHANNEL_MAP[channel]
                self._latest_values[col_name] = val * (1000.0 if unit == "kwh" else 1.0)
                updated = True
            elif channel in INSTANT_CHANNEL_MAP:
                col_name = INSTANT_CHANNEL_MAP[channel]
                self._latest_values[col_name] = val
                updated = True
            else:
                continue

            ts = parse_api_timestamp(last_ts_raw)
            if newest_ts is None or ts > newest_ts:
                newest_ts = ts

        if not updated and not self._latest_values:
            return None

        if newest_ts is not None:
            self._latest_timestamp = newest_ts.isoformat(timespec="seconds")
        elif self._latest_timestamp is None:
            return None

        v = self._latest_values
        imp_total = v.get("import_total_wh", v.get("import_l1_wh", 0.0) + v.get("import_l2_wh", 0.0) + v.get("import_l3_wh", 0.0))
        exp_total = v.get("export_total_wh", v.get("export_l1_wh", 0.0) + v.get("export_l2_wh", 0.0) + v.get("export_l3_wh", 0.0))
        pwr_total = v.get("power_total_w", v.get("power_l1_w", 0.0) + v.get("power_l2_w", 0.0) + v.get("power_l3_w", 0.0))

        return {
            "timestamp": self._latest_timestamp,
            "import_l1_wh": v.get("import_l1_wh", 0.0),
            "import_l2_wh": v.get("import_l2_wh", 0.0),
            "import_l3_wh": v.get("import_l3_wh", 0.0),
            "import_total_wh": imp_total,
            "export_l1_wh": v.get("export_l1_wh", 0.0),
            "export_l2_wh": v.get("export_l2_wh", 0.0),
            "export_l3_wh": v.get("export_l3_wh", 0.0),
            "export_total_wh": exp_total,
            "power_l1_w": v.get("power_l1_w", 0.0),
            "power_l2_w": v.get("power_l2_w", 0.0),
            "power_l3_w": v.get("power_l3_w", 0.0),
            "power_total_w": round(pwr_total, 2),
            "voltage_l1_v": v.get("voltage_l1_v", 0.0),
            "voltage_l2_v": v.get("voltage_l2_v", 0.0),
            "voltage_l3_v": v.get("voltage_l3_v", 0.0),
            "current_l1_a": v.get("current_l1_a", 0.0),
            "current_l2_a": v.get("current_l2_a", 0.0),
            "current_l3_a": v.get("current_l3_a", 0.0),
            "power_factor_l1": v.get("power_factor_l1", 0.0),
            "power_factor_l2": v.get("power_factor_l2", 0.0),
            "power_factor_l3": v.get("power_factor_l3", 0.0),
            "frequency_hz": 50.0,
            "pv_power_w": 0.0,
            "pv_energy_wh": 0.0,
        }
