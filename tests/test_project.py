"""Testy jednostkowe projektu Monitor i analizator energii fotowoltaicznej."""

import os
import sys
from pathlib import Path
import unittest
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from energy_engine import EnergyEngine
from energy_logger import EnergyMeterClient
from pse_client import PseClient
from sample_data_generator import generate_sample_dataset
from solarman_client import SolarmanClient


class TestEnergyProject(unittest.TestCase):

    def test_solarman_excel_loading(self):
        """Weryfikuje parsowanie pobranego pliku Excel ze Solarman."""
        if os.path.exists("solarman_2024_06.xlsx"):
            df = SolarmanClient.load_pv_file("solarman_2024_06.xlsx")
            self.assertFalse(df.empty)
            self.assertIn("timestamp", df.columns)
            self.assertIn("pv_power_w", df.columns)
            self.assertIn("pv_energy_kwh", df.columns)
            self.assertGreater(df["pv_energy_kwh"].sum(), 400.0)

    def test_solarman_csv_loading(self):
        """Weryfikuje parsowanie pliku CSV ze statystykami urządzenia."""
        if os.path.exists("device_recent.csv"):
            df = SolarmanClient.load_pv_file("device_recent.csv")
            self.assertFalse(df.empty)
            self.assertIn("timestamp", df.columns)
            self.assertIn("pv_energy_kwh", df.columns)

    def test_synthetic_history_generator(self):
        """Weryfikuje generator syntetycznych danych pomiarowych."""
        tmp_csv = "test_synthetic.csv"
        try:
            generate_sample_dataset(days=2, step_minutes=30, output_file=tmp_csv)
            self.assertTrue(os.path.exists(tmp_csv))
            df = pd.read_csv(tmp_csv)
            self.assertGreater(len(df), 50)
            self.assertIn("import_total_wh", df.columns)
            self.assertIn("export_total_wh", df.columns)
            self.assertIn("power_total_w", df.columns)
        finally:
            if os.path.exists(tmp_csv):
                os.remove(tmp_csv)

    def test_energy_engine_kpis_and_export(self):
        """Weryfikuje obliczenia wskaźników bilansu energii i eksport do CSV."""
        engine = EnergyEngine()
        if os.path.exists("solarman_2024_06.xlsx"):
            df = engine.load_data(pv_file_path="solarman_2024_06.xlsx")
            kpis = engine.calculate_kpis()
            self.assertGreater(kpis.total_pv_kwh, 0.0)
            self.assertGreater(kpis.autoconsumption_ratio_pct, 0.0)
            self.assertLessEqual(kpis.autoconsumption_ratio_pct, 100.0)
            self.assertGreater(kpis.self_sufficiency_ratio_pct, 0.0)
            self.assertLessEqual(kpis.self_sufficiency_ratio_pct, 100.0)

            # Test eksportu
            tmp_out = "test_export.csv"
            try:
                engine.export_csv(tmp_out)
                self.assertTrue(os.path.exists(tmp_out))
                exp_df = pd.read_csv(tmp_out)
                self.assertEqual(len(exp_df), len(df))
            finally:
                if os.path.exists(tmp_out):
                    os.remove(tmp_out)

    def test_combined_meter_and_pv_loading(self):
        """Weryfikuje integrację danych z licznika FF i paneli PV na wspólnej osi czasu."""
        meter_csv = "FF/ff_cleaned_15min.csv"
        pv_file = "data_solarman/pv_cleaned_15min.csv"
        if os.path.exists(meter_csv) and os.path.exists(pv_file):
            engine = EnergyEngine()
            engine.load_meter_data(meter_csv)
            engine.load_pv_data(pv_file)
            df = engine.rebuild_combined_dataset()

            self.assertFalse(df.empty)
            self.assertIn("timestamp", df.columns)
            self.assertIn("import_kwh", df.columns)
            self.assertIn("export_kwh", df.columns)
            self.assertIn("pv_energy_kwh", df.columns)
            self.assertIn("consumption_kwh", df.columns)
            self.assertIn("autoconsumption_kwh", df.columns)

            kpis = engine.calculate_kpis()
            self.assertGreater(kpis.total_pv_kwh, 1000.0)
            self.assertGreater(kpis.total_import_kwh, 1000.0)
            self.assertGreater(kpis.total_export_kwh, 1000.0)
    def test_database_manager(self):
        """Weryfikuje operacje zapisu i odczytu bazy SQLite."""
        from database import DatabaseManager
        test_db = "test_energy.db"
        try:
            db = DatabaseManager(test_db)
            stats = db.get_summary_stats()
            self.assertIn("meter_readings", stats)
            self.assertIn("pv_production", stats)
            self.assertIn("pse_prices", stats)
            self.assertIn("energy_balance", stats)

            # Test zapisu i odczytu bilansu
            df_sample = pd.DataFrame([{
                "timestamp": "2024-06-14 12:00:00",
                "pv_energy_kwh": 0.5,
                "import_kwh": 0.1,
                "export_kwh": 0.2,
                "consumption_kwh": 0.4,
                "autoconsumption_kwh": 0.3,
                "rce_price_pln_kwh": 0.35,
                "export_value_pln": 0.07,
                "import_cost_pln": 0.05,
                "savings_pln": 0.15,
            }])
            db.save_balance_df(df_sample)
            stats_after = db.get_summary_stats()
            self.assertEqual(stats_after["energy_balance"]["count"], 1)

            # Test faktur
            inv_data = {
                "period": "2024-07",
                "invoice_number": "FAK/TEST",
                "import_t1_kwh": 70.0,
                "import_t2_kwh": 70.0,
                "import_total_kwh": 140.0,
                "export_kwh": 350.0,
                "rcem_rate_pln": 0.268,
                "deposit_assigned_pln": 93.8,
                "deposit_settled_pln": 15.0,
                "deposit_left_pln": 78.8,
                "fixed_fees_pln": 30.0,
                "price_t1_pln": 0.505,
                "price_t2_pln": 0.450,
                "total_due_pln": 45.0,
                "notes": "Test",
            }
            db.save_invoice(inv_data)
            invs = db.load_invoices()
            self.assertEqual(len(invs), 1)
            self.assertEqual(invs.iloc[0]["invoice_number"], "FAK/TEST")
        finally:
            if os.path.exists(test_db):
                os.remove(test_db)

    def test_tau2c_api_series_parsing_and_upsert(self):
        """Weryfikuje parsowanie odpowiedzi api.tau2c.top, tryb przyrostowy since oraz upsert do SQLite."""
        from database import DatabaseManager
        from tau2c_client import Tau2cApiClient

        sample_payload = {
            "next_since": 1796767805,
            "reset": True,
            "series": [
                {
                    "p": "power",
                    "d": "1097BD38E060",
                    "c": "Total_Energy_Import",
                    "k": "energy",
                    "u": "kWh",
                    "pts": [
                        ["2026-12-08 17:00:00 CET", 7197.0],
                        ["2026-12-08 17:15:00 CET", 7197.5],
                    ],
                },
                {
                    "p": "power",
                    "d": "1097BD38E060",
                    "c": "Total_Energy_Export",
                    "k": "energy",
                    "u": "kWh",
                    "pts": [
                        ["2026-12-08 17:00:00 CET", 9716.0],
                    ],
                },
                {
                    "p": "power",
                    "d": "1097BD38E060",
                    "c": "Total_Power",
                    "k": "power",
                    "u": "W",
                    "pts": [
                        ["2026-12-08 17:00:10 CET", 500.0],
                        ["2026-12-08 17:15:10 CET", 700.0],
                    ],
                },
                {
                    "p": "power",
                    "d": "1097BD38E060",
                    "c": "Voltage_L1",
                    "k": "voltage",
                    "u": "V",
                    "pts": [
                        ["2026-12-08 17:00:10 CET", 235.0],
                        ["2026-12-08 17:15:10 CET", 236.0],
                    ],
                },
                {
                    "p": "power",
                    "d": "esp8266-attic",
                    "c": "28FF4DFA0416031D",
                    "k": "temperature",
                    "u": "C",
                    "pts": [["2026-12-06 19:46:12 CET", 19.4]],
                },
            ],
        }

        client = Tau2cApiClient()
        df = client.series_to_meter_df(sample_payload, resample_rule="15min")
        self.assertEqual(len(df), 2)
        self.assertAlmostEqual(float(df["import_total_wh"].iloc[-1]), 7197500.0)
        self.assertAlmostEqual(float(df["export_total_wh"].iloc[-1]), 9716000.0)
        self.assertAlmostEqual(float(df["import_kwh"].iloc[-1]), 0.5)
        self.assertAlmostEqual(float(df["power_total_w"].iloc[0]), 500.0)
        self.assertAlmostEqual(float(df["voltage_l1_v"].iloc[1]), 236.0)

        # Test przyrostowego odpytywania (since + reset=False)
        calls = []

        def fake_fetch(since=None):
            calls.append(since)
            if since is None:
                client.last_next_since = 1796767805
                return sample_payload
            client.last_next_since = 1796767815
            return {
                "next_since": 1796767815,
                "reset": False,
                "series": [
                    {
                        "p": "power",
                        "d": "1097BD38E060",
                        "c": "Total_Power",
                        "k": "power",
                        "u": "W",
                        "pts": [["2026-12-08 17:15:20 CET", 820.0]],
                    }
                ],
            }

        client.fetch_raw_series = fake_fetch
        r1 = client.fetch_latest_reading(incremental=True)
        r2 = client.fetch_latest_reading(incremental=True)
        self.assertEqual(calls, [None, 1796767805])
        self.assertAlmostEqual(r1["power_total_w"], 700.0)
        self.assertAlmostEqual(r2["power_total_w"], 820.0)
        # Wartość energii zachowana z pierwszego odczytu przy reset=False
        self.assertAlmostEqual(r2["import_total_wh"], 7197500.0)

        # Test upsert_meter_df (nie kasuje starych wierszy)
        test_db = "test_tau2c_upsert.db"
        try:
            db = DatabaseManager(test_db)
            old_df = pd.DataFrame([{
                "timestamp": "2026-10-01 12:00:00",
                "import_total_wh": 5000000.0,
                "export_total_wh": 8000000.0,
                "import_kwh": 0.2,
                "export_kwh": 0.0,
                "power_total_w": 300.0,
                "voltage_l1_v": 230.0,
                "voltage_l2_v": 231.0,
                "voltage_l3_v": 232.0,
            }])
            db.upsert_meter_df(old_df)
            db.upsert_meter_df(df)
            loaded = db.load_meter_df()
            self.assertEqual(len(loaded), 3)
        finally:
            if os.path.exists(test_db):
                os.remove(test_db)

    def test_solarman_nbsp_header_and_db_upserts(self):
        """Weryfikuje normalizację twardych spacji w nagłówkach Solarman oraz upsert PV i PSE."""
        from database import DatabaseManager

        tmp_csv = "test_solarman_nbsp.csv"
        test_db = "test_upserts.db"
        try:
            with open(tmp_csv, "w", encoding="utf-8") as f:
                f.write("Zaktualizowany\xa0czas,Total Power Generation(W)\n")
                f.write("2026-11-20 12:00:00,1200\n")
                f.write("2026-11-20 12:15:00,1500\n")

            df_pv = SolarmanClient.load_pv_file(tmp_csv)
            self.assertEqual(len(df_pv), 2)
            self.assertAlmostEqual(float(df_pv["pv_power_w"].iloc[1]), 1500.0)

            db = DatabaseManager(test_db)
            n_pv = db.upsert_pv_df(df_pv)
            self.assertEqual(n_pv, 2)

            n_pse = db.upsert_pse_dict({
                "2026-11-20 12:00:00": 0.42,
                "2026-11-20 12:15:00": 0.45,
            })
            self.assertEqual(n_pse, 2)
            loaded_pse = db.load_pse_df()
            self.assertEqual(len(loaded_pse), 2)
            self.assertAlmostEqual(float(loaded_pse["rce_price_pln_mwh"].iloc[0]), 420.0)
        finally:
            for p in (tmp_csv, test_db):
                if os.path.exists(p):
                    os.remove(p)


if __name__ == "__main__":
    unittest.main()
