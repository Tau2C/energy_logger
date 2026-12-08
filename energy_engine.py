"""Silnik bilansowania energii i analizy finansowej.

Realizuje wyliczenia bilansu PV, zużycia domowego, autokonsumpcji,
samowystarczalności oraz kosztów i przychodów według stawek PSE.
"""

from __future__ import annotations

import datetime
import os
from dataclasses import dataclass
from typing import Dict, Optional, Tuple
import numpy as np
import pandas as pd

from database import DatabaseManager, DEFAULT_DB_PATH
from pse_client import PseClient
from solarman_client import SolarmanClient
from tau2c_client import DEFAULT_TAU2C_BASE_URL, DEFAULT_TAU2C_PROJECT, Tau2cApiClient


@dataclass
class EnergyKPIs:
    """Zestaw głównych wskaźników bilansu energii."""

    total_pv_kwh: float
    total_import_kwh: float
    total_export_kwh: float
    total_consumption_kwh: float
    autoconsumption_kwh: float
    autoconsumption_ratio_pct: float
    self_sufficiency_ratio_pct: float
    net_grid_kwh: float
    export_revenue_pln: float
    import_cost_pln: float
    net_financial_pln: float
    savings_pln: float


class EnergyEngine:
    """Silnik przetwarzania szeregów czasowych energii."""

    def __init__(self, pse_client: Optional[PseClient] = None, db_manager: Optional[DatabaseManager] = None):
        self.pse_client = pse_client or PseClient()
        self.db_manager = db_manager or DatabaseManager()
        self.df_raw: pd.DataFrame = pd.DataFrame()
        self.df_processed: pd.DataFrame = pd.DataFrame()
        self.df_view: pd.DataFrame = pd.DataFrame()
        self.df_meter_loaded: pd.DataFrame = pd.DataFrame()
        self.df_pv_loaded: pd.DataFrame = pd.DataFrame()
        self.meter_source_name: str = ""
        self.pv_source_name: str = ""
        self.settlement_mode: str = "Miesięczna (RCEm)"

    def load_from_database(
        self,
        db_path: str = DEFAULT_DB_PATH,
        default_import_tariff_pln: float = 0.95,
        settlement_mode: str = "Miesięczna (RCEm)",
        join_mode: str = "outer",
    ) -> pd.DataFrame:
        """Ładuje dane bezpośrednio z bazy SQLite (tabele meter_readings i pv_production)."""
        self.db_manager = DatabaseManager(db_path)
        self.df_meter_loaded = self.db_manager.load_meter_df()
        self.df_pv_loaded = self.db_manager.load_pv_df()
        self.meter_source_name = f"SQLite:{os.path.basename(db_path)}[meter]"
        self.pv_source_name = f"SQLite:{os.path.basename(db_path)}[pv]"
        res = self.rebuild_combined_dataset(default_import_tariff_pln, settlement_mode, join_mode=join_mode)
        self.db_manager.save_balance_df(self.df_raw)
        return res

    def save_to_database(self, db_path: str = DEFAULT_DB_PATH) -> None:
        """Zapisuje bieżący bilans energii do tabeli energy_balance w bazie SQLite."""
        if not self.df_raw.empty:
            db = DatabaseManager(db_path)
            db.save_balance_df(self.df_raw)

    def load_data(
        self,
        meter_csv_path: Optional[str] = None,
        pv_file_path: Optional[str] = None,
        default_import_tariff_pln: float = 0.95,
        settlement_mode: str = "Miesięczna (RCEm)",
    ) -> pd.DataFrame:
        """Ładuje i integruje dane z licznika oraz z falownika PV zachowując oba źródła."""
        if meter_csv_path:
            self.load_meter_data(meter_csv_path)

        if pv_file_path:
            self.load_pv_data(pv_file_path)

        return self.rebuild_combined_dataset(default_import_tariff_pln, settlement_mode)

    @staticmethod
    def _is_raw_ff_export(csv_path: str) -> bool:
        """Sprawdza, czy plik CSV to surowy eksport z aplikacji F&F FOX (Device:/Param,)."""
        with open(csv_path, "r", encoding="utf-8", errors="ignore") as f:
            first_line = f.readline().strip()
        return first_line.startswith("Device:") or first_line.startswith("Param,")

    def load_meter_data(self, meter_csv_path: str, merge_existing: bool = True, save_to_db: bool = False) -> int:
        """Wczytuje plik z licznika energii (oczyszczony CSV lub surowy eksport F&F) i wylicza przyrosty."""
        if self._is_raw_ff_export(meter_csv_path):
            from ff_importer import process_ff_csv
            df_meter = process_ff_csv(raw_csv_path=meter_csv_path, output_clean_csv=None)
        else:
            df_meter = pd.read_csv(meter_csv_path)

        if "timestamp" not in df_meter.columns:
            raise ValueError(f"Brak kolumny 'timestamp' w pliku: {os.path.basename(meter_csv_path)}")

        df_meter["timestamp"] = pd.to_datetime(df_meter["timestamp"])
        df_meter = df_meter.sort_values("timestamp").reset_index(drop=True)

        if "import_kwh" not in df_meter.columns and "import_total_wh" in df_meter.columns:
            df_meter["import_kwh"] = (df_meter["import_total_wh"].diff().fillna(0.0) / 1000.0).clip(lower=0.0, upper=15.0)
        if "export_kwh" not in df_meter.columns and "export_total_wh" in df_meter.columns:
            df_meter["export_kwh"] = (df_meter["export_total_wh"].diff().fillna(0.0) / 1000.0).clip(lower=0.0, upper=15.0)

        if save_to_db and self.db_manager is not None:
            self.db_manager.upsert_meter_df(df_meter)

        if merge_existing and not self.df_meter_loaded.empty:
            combined = pd.concat([self.df_meter_loaded, df_meter], ignore_index=True)
            combined["timestamp"] = pd.to_datetime(combined["timestamp"])
            combined = combined.sort_values("timestamp").drop_duplicates(subset=["timestamp"], keep="last").reset_index(drop=True)
            self.df_meter_loaded = combined
            fname = os.path.basename(meter_csv_path)
            if fname not in self.meter_source_name:
                self.meter_source_name = f"{self.meter_source_name} + {fname}" if self.meter_source_name else fname
        else:
            self.df_meter_loaded = df_meter
            self.meter_source_name = os.path.basename(meter_csv_path)

        return len(df_meter)

    def load_meter_from_tau2c_api(
        self,
        base_url: str = DEFAULT_TAU2C_BASE_URL,
        project: str = DEFAULT_TAU2C_PROJECT,
        save_to_db: bool = True,
        merge_existing: bool = True,
        default_import_tariff_pln: float = 0.95,
        settlement_mode: Optional[str] = None,
        client: Optional[Tau2cApiClient] = None,
    ) -> int:
        """Pobiera ostatnie pomiary licznika z api.tau2c.top i łączy je z bieżącym zbiorem."""
        api_client = client or Tau2cApiClient(base_url=base_url, project=project)
        df_api, _ = api_client.fetch_meter_df(resample_rule="15min")
        if df_api.empty:
            raise ValueError(f"Brak danych licznika dla projektu '{project}' w {base_url}.")

        if save_to_db and self.db_manager is not None:
            self.db_manager.upsert_meter_df(df_api)

        if merge_existing and not self.df_meter_loaded.empty:
            combined = pd.concat([self.df_meter_loaded, df_api], ignore_index=True)
            combined["timestamp"] = pd.to_datetime(combined["timestamp"])
            combined = combined.sort_values("timestamp").drop_duplicates(subset=["timestamp"], keep="last").reset_index(drop=True)
            self.df_meter_loaded = combined
            api_tag = f"API:{project}"
            if api_tag not in self.meter_source_name:
                self.meter_source_name = f"{self.meter_source_name} + {api_tag}" if self.meter_source_name else api_tag
        else:
            self.df_meter_loaded = df_api
            self.meter_source_name = f"API:{project}"

        self.rebuild_combined_dataset(
            default_import_tariff_pln=default_import_tariff_pln,
            settlement_mode=settlement_mode,
        )
        if save_to_db and self.db_manager is not None:
            self.db_manager.save_balance_df(self.df_raw)

        return len(df_api)

    def load_pv_data(self, pv_path: str, merge_existing: bool = True, save_to_db: bool = False) -> int:
        """Wczytuje dane PV (plik lub folder) ze Solarman i opcjonalnie scala z historią."""
        df_pv = SolarmanClient.load_pv_file(pv_path)
        if save_to_db and self.db_manager is not None:
            self.db_manager.upsert_pv_df(df_pv)

        if merge_existing and not self.df_pv_loaded.empty:
            combined = pd.concat([self.df_pv_loaded, df_pv], ignore_index=True)
            combined["timestamp"] = pd.to_datetime(combined["timestamp"])
            combined = combined.sort_values("timestamp").drop_duplicates(subset=["timestamp"], keep="last").reset_index(drop=True)
            self.df_pv_loaded = combined
            fname = os.path.basename(pv_path)
            if fname not in self.pv_source_name:
                self.pv_source_name = f"{self.pv_source_name} + {fname}" if self.pv_source_name else fname
        else:
            self.df_pv_loaded = df_pv
            self.pv_source_name = os.path.basename(pv_path)

        return len(df_pv)

    def rebuild_combined_dataset(
        self,
        default_import_tariff_pln: float = 0.95,
        settlement_mode: Optional[str] = None,
        join_mode: str = "outer",
    ) -> pd.DataFrame:
        """Łączy załadowany licznik z danymi PV na wspólnej siatce czasowej."""
        if settlement_mode:
            self.settlement_mode = settlement_mode

        if not self.df_meter_loaded.empty and not self.df_pv_loaded.empty:
            m_res = self.df_meter_loaded.set_index("timestamp").resample("15min").mean()
            pv_res = self.df_pv_loaded.set_index("timestamp").resample("15min").agg({
                "pv_power_w": "mean",
                "pv_energy_kwh": "sum",
            }).fillna(0.0)

            # Połączenie na pełną oś czasu (outer join zachowuje całą historię PV przed montażem licznika)
            df = m_res.join(pv_res, how=join_mode).fillna(0.0).reset_index()
            # Jeśli zakresy się nie pokrywają, bierzemy sumę zakresów
            if df.empty:
                df = m_res.join(pv_res, how="outer").fillna(0.0).reset_index()
        elif not self.df_pv_loaded.empty:
            df = self._synthesize_load_for_pv(self.df_pv_loaded)
        elif not self.df_meter_loaded.empty:
            df = self.df_meter_loaded.copy()
        else:
            raise ValueError("Nie załadowano żadnych danych (ani z licznika, ani z PV).")

        self.df_raw = self._calculate_energy_balance(df, default_import_tariff_pln, self.settlement_mode)
        self.df_processed = self.df_raw.copy()
        self.df_view = self.df_raw.copy()
        return self.df_processed

    def _synthesize_load_for_pv(self, df_pv: pd.DataFrame) -> pd.DataFrame:
        """Modeluje realistyczny profil poboru domu dla pomiarów PV ze Solarman."""
        df = df_pv.copy().reset_index(drop=True)
        # Obliczenie energii PV na przedział
        dt_hours = df["timestamp"].diff().dt.total_seconds().fillna(300) / 3600.0
        dt_hours = dt_hours.clip(0.01, 1.0)
        df["pv_energy_kwh"] = (df["pv_power_w"] * dt_hours) / 1000.0

        # Model zużycia domowego zależnego od pory dnia
        hours = df["timestamp"].dt.hour + df["timestamp"].dt.minute / 60.0
        # Baza 300 W, poranny szczyt, wieczorny szczyt
        base_w = 280.0
        morning_peak = 900.0 * np.exp(-((hours - 7.5) ** 2) / 1.5)
        evening_peak = 1400.0 * np.exp(-((hours - 19.5) ** 2) / 4.0)
        day_noise = np.random.RandomState(42).uniform(-40, 60, size=len(df))

        load_w = np.maximum(150.0, base_w + morning_peak + evening_peak + day_noise)
        load_kwh = (load_w * dt_hours) / 1000.0

        # Bilans z siecią
        net_w = load_w - df["pv_power_w"]
        df["power_total_w"] = net_w
        df["import_kwh"] = np.maximum(0.0, load_kwh - df["pv_energy_kwh"])
        df["export_kwh"] = np.maximum(0.0, df["pv_energy_kwh"] - load_kwh)
        df["consumption_kwh"] = load_kwh

        return df

    def _calculate_energy_balance(
        self,
        df: pd.DataFrame,
        default_import_tariff: float,
        settlement_mode: str = "Miesięczna (RCEm)",
    ) -> pd.DataFrame:
        """Wylicza składowe bilansu i dopasowuje ceny rynkowe PSE (RCEm, RCE-d, RCE 15-min)."""
        res = df.copy()

        # Upewnienie się co do kolumn energii
        if "import_kwh" not in res.columns:
            if "import_total_wh" in res.columns:
                res["import_kwh"] = res["import_total_wh"].diff().fillna(0.0).clip(lower=0) / 1000.0
            else:
                res["import_kwh"] = 0.0

        if "export_kwh" not in res.columns:
            if "export_total_wh" in res.columns:
                res["export_kwh"] = res["export_total_wh"].diff().fillna(0.0).clip(lower=0) / 1000.0
            else:
                res["export_kwh"] = 0.0

        if "pv_energy_kwh" not in res.columns:
            if "pv_energy_wh" in res.columns:
                res["pv_energy_kwh"] = res["pv_energy_wh"].diff().fillna(0.0).clip(lower=0) / 1000.0
            elif "pv_power_w" in res.columns:
                dt_h = res["timestamp"].diff().dt.total_seconds().fillna(900) / 3600.0
                res["pv_energy_kwh"] = (res["pv_power_w"] * dt_h) / 1000.0
            else:
                res["pv_energy_kwh"] = 0.0

        # Bilansowanie wektorowe (metoda OSD / art. 4 ustawy o OZE):
        # Gdy w tym samym oknie występuje import i export, rozliczany jest wyłącznie bilans netto
        net_diff = res["import_kwh"] - res["export_kwh"]
        res["import_gross_kwh"] = res["import_kwh"]
        res["export_gross_kwh"] = res["export_kwh"]
        res["import_kwh"] = np.maximum(0.0, net_diff)
        res["export_kwh"] = np.maximum(0.0, -net_diff)

        # Zużycie domu = PV + bilans sieci (import - export)
        if "consumption_kwh" not in res.columns:
            res["consumption_kwh"] = np.maximum(0.0, res["pv_energy_kwh"] + net_diff)

        # Autokonsumpcja = PV - export netto (maksymalnie zużycie)
        res["autoconsumption_kwh"] = np.maximum(0.0, res["pv_energy_kwh"] - res["export_kwh"])
        res["autoconsumption_kwh"] = np.minimum(res["autoconsumption_kwh"], res["consumption_kwh"])

        # Oznaczenie strefy taryfy dwustrefowej G12
        # T2 (pozaszczyt / dolina): 13:00-15:00 oraz 22:00-06:00
        # T1 (szczyt / dzień): pozostałe godziny
        hours = res["timestamp"].dt.hour
        is_t2 = ((hours >= 13) & (hours < 15)) | (hours >= 22) | (hours < 6)
        res["tariff_zone"] = np.where(is_t2, "T2", "T1")

        # Chwilowa moc pobierana przez dom (W)
        if "power_consumption_w" not in res.columns:
            if "pv_power_w" in res.columns and "power_total_w" in res.columns:
                res["power_consumption_w"] = np.maximum(0.0, res["pv_power_w"] + res["power_total_w"])
            elif "power_total_w" in res.columns:
                res["power_consumption_w"] = np.maximum(0.0, res["power_total_w"])
            elif "pv_power_w" in res.columns:
                res["power_consumption_w"] = res["pv_power_w"]
            else:
                res["power_consumption_w"] = 0.0

        # Pobieranie stawek PSE (lokalny cache + baza SQLite bez blokowania wątku GUI)
        start_d = res["timestamp"].min().date()
        end_d = res["timestamp"].max().date()
        pse_dict = self.pse_client.fetch_rce_range(start_d, end_d, allow_network=False)
        if self.db_manager is not None:
            try:
                df_pse_db = self.db_manager.load_pse_df()
                if not df_pse_db.empty:
                    db_dict = dict(
                        zip(
                            df_pse_db["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S"),
                            df_pse_db["rce_price_pln_kwh"],
                        )
                    )
                    db_dict.update(pse_dict)
                    pse_dict = db_dict
            except Exception:
                pass

        def get_rce(ts: pd.Timestamp) -> float:
            ts_str = ts.strftime("%Y-%m-%d %H:%M:%S")
            if ts_str in pse_dict:
                return pse_dict[ts_str]
            ts_hour = ts.replace(minute=0, second=0).strftime("%Y-%m-%d %H:%M:%S")
            if ts_hour in pse_dict:
                return pse_dict[ts_hour]
            return 0.35

        res["rce_15min_pln_kwh"] = res["timestamp"].apply(get_rce)

        # Obliczenie stawek dobowych (RCE-d) i miesięcznych (RCEm)
        res["_date"] = res["timestamp"].dt.date
        res["_ym"] = res["timestamp"].dt.strftime("%Y-%m")
        res["rce_daily_pln_kwh"] = res.groupby("_date")["rce_15min_pln_kwh"].transform("mean")
        res["rce_monthly_pln_kwh"] = res.groupby("_ym")["rce_15min_pln_kwh"].transform("mean")

        # Przypisanie stawki rozliczeniowej w zależności od wybranego trybu
        mode_lower = settlement_mode.lower()
        if "miesięczna" in mode_lower or "rcem" in mode_lower:
            res["rce_price_pln_kwh"] = res["rce_monthly_pln_kwh"]
        elif "dzienna" in mode_lower or "rce-d" in mode_lower:
            res["rce_price_pln_kwh"] = res["rce_daily_pln_kwh"]
        else:
            res["rce_price_pln_kwh"] = res["rce_15min_pln_kwh"]

        res.drop(columns=["_date", "_ym"], errors="ignore", inplace=True)
        res["import_tariff_pln_kwh"] = default_import_tariff

        # Strefy taryfowe G12: T1 (Dzień 6-13, 15-22), T2 (Noc i dolina 13-15, 22-6)
        h = res["timestamp"].dt.hour
        is_t1 = ((h >= 6) & (h < 13)) | ((h >= 15) & (h < 22))
        res["tariff_zone"] = np.where(is_t1, "T1", "T2")
        res["import_t1_kwh"] = np.where(is_t1, res["import_kwh"], 0.0)
        res["import_t2_kwh"] = np.where(~is_t1, res["import_kwh"], 0.0)
        res["export_t1_kwh"] = np.where(is_t1, res["export_kwh"], 0.0)
        res["export_t2_kwh"] = np.where(~is_t1, res["export_kwh"], 0.0)

        # Wartości finansowe
        res["export_value_pln"] = res["export_kwh"] * res["rce_price_pln_kwh"]
        res["import_cost_pln"] = res["import_kwh"] * res["import_tariff_pln_kwh"]
        res["savings_pln"] = res["autoconsumption_kwh"] * res["import_tariff_pln_kwh"]

        return res

    def calculate_monthly_settlement_and_comparison(
        self,
        price_t1: float = 0.50500,
        price_t2: float = 0.45010,
        fixed_monthly_fee: float = 31.27,
        vat_rate_pct: float = 23.0,
    ) -> pd.DataFrame:
        """Wylicza miesięczny bilans prosumencki, symulację depozytu oraz porównanie z fakturami (ceny NETTO + VAT)."""
        if self.df_raw.empty:
            return pd.DataFrame()

        df = self.df_raw.copy()
        df["_ym"] = df["timestamp"].dt.strftime("%Y-%m")

        # Agregacja miesięczna
        monthly = df.groupby("_ym").agg({
            "pv_energy_kwh": "sum",
            "import_kwh": "sum",
            "export_kwh": "sum",
            "import_t1_kwh": "sum",
            "import_t2_kwh": "sum",
            "export_t1_kwh": "sum",
            "export_t2_kwh": "sum",
            "consumption_kwh": "sum",
            "autoconsumption_kwh": "sum",
            "export_value_pln": "sum",
            "rce_price_pln_kwh": "mean",
        }).reset_index()

        monthly.rename(columns={"_ym": "period"}, inplace=True)

        # Obliczenie efektywnej stawki RCEm dla miesiąca
        monthly["calc_rcem_rate"] = np.where(
            monthly["export_kwh"] > 0,
            monthly["export_value_pln"] / monthly["export_kwh"],
            monthly["rce_price_pln_kwh"]
        )

        monthly["calc_deposit_assigned"] = monthly["export_value_pln"]
        monthly["calc_active_energy_cost"] = (
            monthly["import_t1_kwh"] * price_t1 + monthly["import_t2_kwh"] * price_t2
        )
        monthly["calc_fixed_fees"] = fixed_monthly_fee

        # Symulacja running balance depozytu prosumenckiego
        running_deposit = 0.0
        deposit_start_list = []
        deposit_settled_list = []
        deposit_left_list = []
        total_due_net_list = []
        total_due_gross_list = []

        for _, row in monthly.iterrows():
            d_start = running_deposit
            deposit_start_list.append(round(d_start, 2))
            avail = d_start + row["calc_deposit_assigned"]
            # Depozyt prosumencki rozlicza koszt energii czynnej pobranej netto
            settled = min(avail, row["calc_active_energy_cost"])
            left = avail - settled
            deposit_settled_list.append(round(settled, 2))
            deposit_left_list.append(round(left, 2))
            running_deposit = left

            # Należność netto = niedopłata za energię czynną netto + opłaty stałe dystrybucyjne netto
            net_due = max(0.0, row["calc_active_energy_cost"] - settled) + row["calc_fixed_fees"]
            gross_due = net_due * (1.0 + vat_rate_pct / 100.0)
            total_due_net_list.append(round(net_due, 2))
            total_due_gross_list.append(round(gross_due, 2))

        monthly["calc_deposit_start"] = deposit_start_list
        monthly["calc_deposit_settled"] = deposit_settled_list
        monthly["calc_deposit_left"] = deposit_left_list
        monthly["calc_total_due_net"] = total_due_net_list
        monthly["calc_total_due"] = total_due_gross_list

        # Dołączenie wpisanych faktur z bazy
        invoices_df = self.db_manager.load_invoices()
        if not invoices_df.empty:
            merged = pd.merge(monthly, invoices_df, on="period", how="left", suffixes=("", "_inv"))
        else:
            merged = monthly.copy()
            for col in [
                "invoice_number", "import_t1_kwh_inv", "import_t2_kwh_inv", "import_total_kwh",
                "export_t1_kwh_inv", "export_t2_kwh_inv", "export_total_kwh", "export_kwh_inv",
                "rcem_rate_pln", "deposit_assigned_pln", "deposit_settled_pln",
                "deposit_left_pln", "fixed_fees_pln", "price_t1_pln", "price_t2_pln", "total_due_pln", "notes"
            ]:
                merged[col] = np.nan

        # Obliczenie odchyłek względem faktury jeśli faktura istnieje
        has_inv = merged["invoice_number"].notna()
        # Odchyłki importu
        inv_imp_tot = merged["import_total_kwh"].fillna(merged.get("import_t1_kwh_inv", 0) + merged.get("import_t2_kwh_inv", 0))
        merged["diff_import_kwh"] = np.where(has_inv, merged["import_kwh"] - inv_imp_tot, np.nan)
        merged["diff_import_t1"] = np.where(has_inv, merged["import_t1_kwh"] - merged.get("import_t1_kwh_inv", 0), np.nan)
        merged["diff_import_t2"] = np.where(has_inv, merged["import_t2_kwh"] - merged.get("import_t2_kwh_inv", 0), np.nan)

        # Odchyłki exportu
        inv_exp_tot = merged.get("export_total_kwh", merged.get("export_kwh_inv", np.nan))
        merged["diff_export_kwh"] = np.where(has_inv, merged["export_kwh"] - inv_exp_tot, np.nan)
        if "export_t1_kwh_inv" in merged.columns:
            merged["diff_export_t1"] = np.where(has_inv, merged["export_t1_kwh"] - merged["export_t1_kwh_inv"], np.nan)
        if "export_t2_kwh_inv" in merged.columns:
            merged["diff_export_t2"] = np.where(has_inv, merged["export_t2_kwh"] - merged["export_t2_kwh_inv"], np.nan)

        merged["diff_deposit_pln"] = np.where(has_inv, merged["calc_deposit_assigned"] - merged["deposit_assigned_pln"], np.nan)
        merged["diff_settled_pln"] = np.where(has_inv, merged["calc_deposit_settled"] - merged["deposit_settled_pln"], np.nan)
        merged["diff_due_pln"] = np.where(has_inv, merged["calc_total_due"] - merged["total_due_pln"], np.nan)

        def eval_status(row):
            if pd.isna(row.get("invoice_number")):
                return "Brak faktury"
            diff_exp = abs(row["diff_export_kwh"]) if pd.notna(row["diff_export_kwh"]) else 0.0
            exp_ref = row.get("export_total_kwh", row.get("export_kwh_inv", 1.0))
            if pd.isna(exp_ref) or exp_ref <= 0:
                exp_ref = 1.0
            pct = (diff_exp / exp_ref) * 100.0
            if pct <= 1.5:
                return "Zgodne (<1.5%)"
            elif pct <= 5.0:
                return "Drobna różnica (1.5-5%)"
            else:
                return "Rozbieżność (>5%)"

        merged["match_status"] = merged.apply(eval_status, axis=1)
        return merged

    def filter_and_aggregate(
        self,
        start_date: Optional[datetime.date] = None,
        end_date: Optional[datetime.date] = None,
        aggregation: str = "Raw",
    ) -> pd.DataFrame:
        """Filtruje zakres dat i agreguje dane (Raw, 1H, 1D, 1M)."""
        df = self.df_raw.copy()
        if df.empty:
            return df

        if start_date:
            df = df[df["timestamp"].dt.date >= start_date]
        if end_date:
            df = df[df["timestamp"].dt.date <= end_date]

        if aggregation == "Raw":
            self.df_processed = df
            return self.df_processed

        rule_map = {
            "Godzinowa": "1h",
            "Dobowa": "1D",
            "Miesięczna": "1ME",
        }
        rule = rule_map.get(aggregation, "1D")

        # Kolumny sumowane i średnie
        sum_cols = [
            "pv_energy_kwh",
            "import_kwh",
            "export_kwh",
            "consumption_kwh",
            "autoconsumption_kwh",
            "export_value_pln",
            "import_cost_pln",
            "savings_pln",
        ]
        mean_cols = [
            c
            for c in [
                "pv_power_w",
                "power_total_w",
                "voltage_l1_v",
                "frequency_hz",
                "rce_price_pln_kwh",
                "rce_monthly_pln_kwh",
                "rce_daily_pln_kwh",
                "rce_15min_pln_kwh",
            ]
            if c in df.columns
        ]

        df_idx = df.set_index("timestamp")
        agg_dict = {col: "sum" for col in sum_cols if col in df_idx.columns}
        for c in mean_cols:
            agg_dict[c] = "mean"

        df_agg = df_idx.resample(rule).agg(agg_dict).reset_index()
        self.df_processed = df_agg
        return self.df_processed

    def calculate_kpis(self) -> EnergyKPIs:
        """Oblicza syntetyczne wskaźniki podsumowujące (KPI)."""
        df = self.df_processed
        if df.empty:
            return EnergyKPIs(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)

        tot_pv = float(df["pv_energy_kwh"].sum()) if "pv_energy_kwh" in df else 0.0
        tot_imp = float(df["import_kwh"].sum()) if "import_kwh" in df else 0.0
        tot_exp = float(df["export_kwh"].sum()) if "export_kwh" in df else 0.0
        tot_con = float(df["consumption_kwh"].sum()) if "consumption_kwh" in df else 0.0
        tot_auto = float(df["autoconsumption_kwh"].sum()) if "autoconsumption_kwh" in df else 0.0

        auto_ratio = (tot_auto / tot_pv * 100.0) if tot_pv > 0 else 0.0
        self_suff = (tot_auto / tot_con * 100.0) if tot_con > 0 else 0.0
        net_grid = tot_exp - tot_imp

        exp_rev = float(df["export_value_pln"].sum()) if "export_value_pln" in df else 0.0
        imp_cost = float(df["import_cost_pln"].sum()) if "import_cost_pln" in df else 0.0
        net_fin = exp_rev - imp_cost
        savings = float(df["savings_pln"].sum()) if "savings_pln" in df else 0.0

        return EnergyKPIs(
            total_pv_kwh=round(tot_pv, 2),
            total_import_kwh=round(tot_imp, 2),
            total_export_kwh=round(tot_exp, 2),
            total_consumption_kwh=round(tot_con, 2),
            autoconsumption_kwh=round(tot_auto, 2),
            autoconsumption_ratio_pct=round(auto_ratio, 1),
            self_sufficiency_ratio_pct=round(self_suff, 1),
            net_grid_kwh=round(net_grid, 2),
            export_revenue_pln=round(exp_rev, 2),
            import_cost_pln=round(imp_cost, 2),
            net_financial_pln=round(net_fin, 2),
            savings_pln=round(savings, 2),
        )

    def export_csv(self, output_filepath: str) -> str:
        """Eksportuje przetworzone i zagregowane dane do pliku CSV."""
        if self.df_processed.empty:
            raise ValueError("Brak danych do wyeksportowania.")
        self.df_processed.to_csv(output_filepath, index=False, encoding="utf-8")
        return output_filepath
