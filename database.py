"""Moduł bazy danych SQLite dla projektu bilansowania energii.

Przechowuje dane z licznika sieciowego F&F FOX, falownika SolarmanPV
oraz rynkowych cen energii PSE (RCE / RCEm) w relacyjnej bazie SQLite.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
from typing import Iterator, Optional
import numpy as np
import pandas as pd

DEFAULT_DB_PATH = "energy_data.db"


class DatabaseManager:
    """Zarządza relacyjną bazą danych SQLite dla pomiarów energii i cen PSE."""

    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        self._init_schema()

    @contextlib.contextmanager
    def get_connection(self) -> Iterator[sqlite3.Connection]:
        """Tworzy połączenie z bazą SQLite i zamyka je po wyjściu z bloku with."""
        conn = sqlite3.connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        """Tworzy tabele i indeksy czasowe, jeśli jeszcze nie istnieją."""
        with self.get_connection() as conn:
            cur = conn.cursor()

            # Tabela pomiarów licznika sieciowego F&F FOX
            cur.execute("""
                CREATE TABLE IF NOT EXISTS meter_readings (
                    timestamp TEXT PRIMARY KEY,
                    import_total_wh REAL,
                    export_total_wh REAL,
                    import_kwh REAL,
                    export_kwh REAL,
                    power_total_w REAL,
                    voltage_l1_v REAL,
                    voltage_l2_v REAL,
                    voltage_l3_v REAL
                )
            """)

            # Tabela produkcji instalacji PV Solarman
            cur.execute("""
                CREATE TABLE IF NOT EXISTS pv_production (
                    timestamp TEXT PRIMARY KEY,
                    pv_power_w REAL,
                    pv_energy_kwh REAL
                )
            """)

            # Tabela rynkowych cen energii PSE (RCE / RCEm)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS pse_prices (
                    timestamp TEXT PRIMARY KEY,
                    rce_price_pln_kwh REAL,
                    rce_price_pln_mwh REAL,
                    business_date TEXT
                )
            """)

            # Tabela zintegrowanego bilansu energii
            cur.execute("""
                CREATE TABLE IF NOT EXISTS energy_balance (
                    timestamp TEXT PRIMARY KEY,
                    pv_energy_kwh REAL,
                    import_kwh REAL,
                    export_kwh REAL,
                    consumption_kwh REAL,
                    autoconsumption_kwh REAL,
                    rce_price_pln_kwh REAL,
                    export_value_pln REAL,
                    import_cost_pln REAL,
                    savings_pln REAL
                )
            """)

            # Tabela faktur prosumenckich ze wszystkimi pozycjami
            cur.execute("""
                CREATE TABLE IF NOT EXISTS invoices (
                    period TEXT PRIMARY KEY,
                    invoice_number TEXT,
                    import_t1_kwh REAL DEFAULT 0.0,
                    import_t2_kwh REAL DEFAULT 0.0,
                    import_total_kwh REAL DEFAULT 0.0,
                    export_t1_kwh REAL DEFAULT 0.0,
                    export_t2_kwh REAL DEFAULT 0.0,
                    export_total_kwh REAL DEFAULT 0.0,
                    export_kwh REAL DEFAULT 0.0,
                    price_t1_pln REAL DEFAULT 0.50500,
                    price_t2_pln REAL DEFAULT 0.45010,
                    rate_quality_pln REAL DEFAULT 0.02420,
                    rate_network_var_t1_pln REAL DEFAULT 0.28500,
                    rate_network_var_t2_pln REAL DEFAULT 0.06500,
                    rate_oze_pln REAL DEFAULT 0.0,
                    rate_cogen_pln REAL DEFAULT 0.00618,
                    fee_transition_pln REAL DEFAULT 0.33,
                    fee_network_fixed_pln REAL DEFAULT 5.50,
                    fee_power_pln REAL DEFAULT 13.00,
                    fee_subscription_pln REAL DEFAULT 6.00,
                    discount_10pct_energy_pln REAL DEFAULT 0.0,
                    discount_10pct_dist_pln REAL DEFAULT 0.0,
                    discount_10pct_pln REAL DEFAULT 0.0,
                    fixed_fees_pln REAL DEFAULT 31.27,
                    rcem_rate_pln REAL DEFAULT 0.0,
                    deposit_assigned_pln REAL DEFAULT 0.0,
                    deposit_settled_pln REAL DEFAULT 0.0,
                    deposit_left_pln REAL DEFAULT 0.0,
                    vat_rate_pct REAL DEFAULT 23.0,
                    total_net_pln REAL DEFAULT 0.0,
                    vat_amount_pln REAL DEFAULT 0.0,
                    total_due_pln REAL DEFAULT 0.0,
                    notes TEXT
                )
            """)

            # Automatyczna migracja dla istniejących baz danych
            cur.execute("PRAGMA table_info(invoices)")
            existing_cols = {row[1] for row in cur.fetchall()}
            needed_cols = {
                "export_t1_kwh": "REAL DEFAULT 0.0",
                "export_t2_kwh": "REAL DEFAULT 0.0",
                "export_total_kwh": "REAL DEFAULT 0.0",
                "rate_quality_pln": "REAL DEFAULT 0.02420",
                "rate_network_var_t1_pln": "REAL DEFAULT 0.28500",
                "rate_network_var_t2_pln": "REAL DEFAULT 0.06500",
                "rate_oze_pln": "REAL DEFAULT 0.0",
                "rate_cogen_pln": "REAL DEFAULT 0.00618",
                "fee_transition_pln": "REAL DEFAULT 0.33",
                "discount_10pct_energy_pln": "REAL DEFAULT 0.0",
                "discount_10pct_dist_pln": "REAL DEFAULT 0.0",
                "discount_10pct_pln": "REAL DEFAULT 0.0",
                "fee_network_fixed_pln": "REAL DEFAULT 5.50",
                "fee_power_pln": "REAL DEFAULT 13.00",
                "fee_subscription_pln": "REAL DEFAULT 6.00",
                "vat_rate_pct": "REAL DEFAULT 23.0",
                "total_net_pln": "REAL DEFAULT 0.0",
                "vat_amount_pln": "REAL DEFAULT 0.0",
            }
            for col_name, col_def in needed_cols.items():
                if col_name not in existing_cols:
                    cur.execute(f"ALTER TABLE invoices ADD COLUMN {col_name} {col_def}")

            # Indeksy przyspieszające filtrowanie zakresów dat
            cur.execute("CREATE INDEX IF NOT EXISTS idx_meter_ts ON meter_readings(timestamp)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_pv_ts ON pv_production(timestamp)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_pse_ts ON pse_prices(timestamp)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_balance_ts ON energy_balance(timestamp)")

            # Tabela pozycji faktury (wiersze składników)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS invoice_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    invoice_number TEXT,
                    period TEXT,
                    component TEXT,
                    unit TEXT,
                    quantity REAL DEFAULT 0.0,
                    unit_price_net REAL DEFAULT 0.0,
                    total_net REAL DEFAULT 0.0,
                    vat_pct REAL DEFAULT 23.0
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_inv_items_num ON invoice_items(invoice_number)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_inv_items_per ON invoice_items(period)")

            # Tabela nagłówków faktur (podsumowanie całego okresu)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS invoice_headers (
                    invoice_number TEXT PRIMARY KEY,
                    period_start TEXT,
                    period_end TEXT,
                    total_net_pln REAL DEFAULT 0.0,
                    vat_amount_pln REAL DEFAULT 0.0,
                    total_due_pln REAL DEFAULT 0.0,
                    deposit_settled_pln REAL DEFAULT 0.0,
                    deposit_left_pln REAL DEFAULT 0.0,
                    notes TEXT
                )
            """)

            # Domyślny wpis rzeczywistej faktury użytkownika (2024-07) jeśli pusta
            cur.execute("SELECT COUNT(*) FROM invoices")
            if cur.fetchone()[0] == 0:
                cur.execute("""
                    INSERT INTO invoices (
                        period, invoice_number, import_t1_kwh, import_t2_kwh, import_total_kwh,
                        export_t1_kwh, export_t2_kwh, export_total_kwh, export_kwh,
                        price_t1_pln, price_t2_pln, rate_quality_pln, rate_network_var_t1_pln, rate_network_var_t2_pln,
                        rate_oze_pln, rate_cogen_pln, discount_10pct_pln, fee_network_fixed_pln, fee_power_pln, fee_subscription_pln,
                        rcem_rate_pln, deposit_assigned_pln, deposit_settled_pln, deposit_left_pln, fixed_fees_pln, total_due_pln, notes
                    ) VALUES (
                        '2024-07', 'FAK/2024/07/001', 73.0, 69.0, 142.0,
                        270.0, 90.0, 360.0, 360.0,
                        0.50500, 0.45010, 0.02420, 0.28500, 0.06500,
                        0.0, 0.00618, 0.0, 5.50, 13.00, 6.00,
                        0.26819, 96.55, 17.38, 79.17, 31.27, 48.65,
                        'Rzeczywista faktura prosumencka G12 lipiec 2024'
                    )
                """)

            conn.commit()

    def import_meter_csv(self, csv_path: str = "FF/ff_cleaned_15min.csv") -> int:
        """Importuje pomiary z licznika F&F FOX do bazy SQLite."""
        if not os.path.exists(csv_path):
            raise FileNotFoundError(f"Nie znaleziono pliku: {csv_path}")

        df = pd.read_csv(csv_path)
        df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.strftime("%Y-%m-%d %H:%M:%S")

        if "import_kwh" not in df.columns and "import_total_wh" in df.columns:
            df["import_kwh"] = (df["import_total_wh"].diff().fillna(0.0) / 1000.0).clip(lower=0.0, upper=15.0)
        if "export_kwh" not in df.columns and "export_total_wh" in df.columns:
            df["export_kwh"] = (df["export_total_wh"].diff().fillna(0.0) / 1000.0).clip(lower=0.0, upper=15.0)

        cols_to_keep = [
            "timestamp", "import_total_wh", "export_total_wh", "import_kwh", "export_kwh",
            "power_total_w", "voltage_l1_v", "voltage_l2_v", "voltage_l3_v"
        ]
        available_cols = [c for c in cols_to_keep if c in df.columns]
        df_sub = df[available_cols].drop_duplicates(subset=["timestamp"])

        with self.get_connection() as conn:
            df_sub.to_sql("meter_readings", conn, if_exists="replace", index=False)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_meter_ts ON meter_readings(timestamp)")

        return len(df_sub)

    def upsert_meter_df(self, df: pd.DataFrame) -> int:
        """Dopisuje lub aktualizuje pomiary licznika w bazie SQLite bez usuwania historii."""
        if df.empty:
            return 0

        df_work = df.copy()
        df_work["timestamp"] = pd.to_datetime(df_work["timestamp"]).dt.strftime("%Y-%m-%d %H:%M:%S")

        if "import_kwh" not in df_work.columns and "import_total_wh" in df_work.columns:
            df_work["import_kwh"] = (df_work["import_total_wh"].diff().fillna(0.0) / 1000.0).clip(lower=0.0, upper=15.0)
        if "export_kwh" not in df_work.columns and "export_total_wh" in df_work.columns:
            df_work["export_kwh"] = (df_work["export_total_wh"].diff().fillna(0.0) / 1000.0).clip(lower=0.0, upper=15.0)

        cols = [
            "timestamp", "import_total_wh", "export_total_wh", "import_kwh", "export_kwh",
            "power_total_w", "voltage_l1_v", "voltage_l2_v", "voltage_l3_v"
        ]
        for col in cols:
            if col not in df_work.columns:
                df_work[col] = None

        df_sub = df_work[cols].drop_duplicates(subset=["timestamp"], keep="last")
        rows = [
            tuple(None if pd.isna(v) else (str(v) if idx == 0 else float(v)) for idx, v in enumerate(r))
            for r in df_sub.itertuples(index=False, name=None)
        ]

        placeholders = ", ".join(["?"] * len(cols))
        col_str = ", ".join(cols)
        sql = f"INSERT OR REPLACE INTO meter_readings ({col_str}) VALUES ({placeholders})"

        with self.get_connection() as conn:
            conn.executemany(sql, rows)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_meter_ts ON meter_readings(timestamp)")
            conn.commit()

        return len(rows)

    def import_pv_csv(self, csv_path: str = "data_solarman/pv_cleaned_15min.csv") -> int:
        """Importuje pomiary PV Solarman do bazy SQLite."""
        if not os.path.exists(csv_path):
            raise FileNotFoundError(f"Nie znaleziono pliku: {csv_path}")

        df = pd.read_csv(csv_path)
        df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.strftime("%Y-%m-%d %H:%M:%S")
        df_sub = df[["timestamp", "pv_power_w", "pv_energy_kwh"]].drop_duplicates(subset=["timestamp"])

        with self.get_connection() as conn:
            df_sub.to_sql("pv_production", conn, if_exists="replace", index=False)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pv_ts ON pv_production(timestamp)")

        return len(df_sub)

    def upsert_pv_df(self, df: pd.DataFrame) -> int:
        """Dopisuje lub aktualizuje pomiary PV w bazie SQLite bez usuwania historii."""
        if df.empty:
            return 0

        df_work = df.copy()
        df_work["timestamp"] = pd.to_datetime(df_work["timestamp"])
        # Agregacja do 15-min siatki zgodnej z tabelą pv_production
        df_15 = (
            df_work.set_index("timestamp")[["pv_power_w", "pv_energy_kwh"]]
            .resample("15min")
            .agg({"pv_power_w": "mean", "pv_energy_kwh": "sum"})
            .dropna(subset=["pv_power_w"])
            .reset_index()
        )
        df_15["timestamp"] = df_15["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S")
        rows = [
            (str(r.timestamp), float(r.pv_power_w), float(r.pv_energy_kwh))
            for r in df_15.itertuples(index=False)
        ]

        with self.get_connection() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO pv_production (timestamp, pv_power_w, pv_energy_kwh) VALUES (?, ?, ?)",
                rows,
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pv_ts ON pv_production(timestamp)")
            conn.commit()

        return len(rows)

    def import_pse_csv(self, csv_path: str = "cache_pse/rce_full.csv") -> int:
        """Importuje bazę stawek rynkowych PSE do bazy SQLite."""
        if not os.path.exists(csv_path):
            raise FileNotFoundError(f"Nie znaleziono pliku: {csv_path}")

        df = pd.read_csv(csv_path)
        df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.strftime("%Y-%m-%d %H:%M:%S")
        cols = [c for c in ["timestamp", "rce_price_pln_kwh", "rce_price_pln_mwh", "business_date"] if c in df.columns]
        df_sub = df[cols].drop_duplicates(subset=["timestamp"])

        with self.get_connection() as conn:
            df_sub.to_sql("pse_prices", conn, if_exists="replace", index=False)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pse_ts ON pse_prices(timestamp)")

        return len(df_sub)

    def upsert_pse_dict(self, rce_dict: dict[str, float]) -> int:
        """Dopisuje lub aktualizuje stawki rynkowe PSE (RCE) w bazie SQLite."""
        if not rce_dict:
            return 0

        rows = []
        for ts_str, price_kwh in rce_dict.items():
            ts_clean = str(ts_str).strip()
            bdate = ts_clean[:10]
            p_kwh = float(price_kwh)
            rows.append((ts_clean, p_kwh, round(p_kwh * 1000.0, 2), bdate))

        with self.get_connection() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO pse_prices (
                    timestamp, rce_price_pln_kwh, rce_price_pln_mwh, business_date
                ) VALUES (?, ?, ?, ?)
                """,
                rows,
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pse_ts ON pse_prices(timestamp)")
            conn.commit()

        return len(rows)

    def import_all(
        self,
        meter_csv: str = "FF/ff_cleaned_15min.csv",
        pv_csv: str = "data_solarman/pv_cleaned_15min.csv",
        pse_csv: str = "cache_pse/rce_full.csv",
    ) -> dict[str, int]:
        """Importuje wszystkie pliki CSV do odpowiednich tabel bazy SQLite."""
        counts = {}
        if os.path.exists(meter_csv):
            counts["meter_readings"] = self.import_meter_csv(meter_csv)
        if os.path.exists(pv_csv):
            counts["pv_production"] = self.import_pv_csv(pv_csv)
        if os.path.exists(pse_csv):
            counts["pse_prices"] = self.import_pse_csv(pse_csv)
        return counts

    def load_meter_df(self) -> pd.DataFrame:
        """Wczytuje pomiary licznika z bazy SQLite."""
        with self.get_connection() as conn:
            df = pd.read_sql_query("SELECT * FROM meter_readings ORDER BY timestamp ASC", conn)
        if not df.empty:
            df["timestamp"] = pd.to_datetime(df["timestamp"])
        return df

    def load_pv_df(self) -> pd.DataFrame:
        """Wczytuje pomiary falownika PV z bazy SQLite."""
        with self.get_connection() as conn:
            df = pd.read_sql_query("SELECT * FROM pv_production ORDER BY timestamp ASC", conn)
        if not df.empty:
            df["timestamp"] = pd.to_datetime(df["timestamp"])
        return df

    def load_pse_df(self) -> pd.DataFrame:
        """Wczytuje stawki cen PSE z bazy SQLite."""
        with self.get_connection() as conn:
            df = pd.read_sql_query("SELECT * FROM pse_prices ORDER BY timestamp ASC", conn)
        if not df.empty:
            df["timestamp"] = pd.to_datetime(df["timestamp"])
        return df

    def save_balance_df(self, df: pd.DataFrame) -> None:
        """Zapisuje przeliczony bilans energii do tabeli energy_balance."""
        if df.empty:
            return
        df_save = df.copy()
        if "timestamp" in df_save.columns:
            df_save["timestamp"] = pd.to_datetime(df_save["timestamp"]).dt.strftime("%Y-%m-%d %H:%M:%S")

        cols = [
            "timestamp", "pv_energy_kwh", "import_kwh", "export_kwh",
            "consumption_kwh", "autoconsumption_kwh", "rce_price_pln_kwh",
            "export_value_pln", "import_cost_pln", "savings_pln"
        ]
        available = [c for c in cols if c in df_save.columns]
        with self.get_connection() as conn:
            df_save[available].to_sql("energy_balance", conn, if_exists="replace", index=False)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_balance_ts ON energy_balance(timestamp)")

    def load_invoices(self) -> pd.DataFrame:
        """Wczytuje listę faktur z bazy SQLite."""
        with self.get_connection() as conn:
            df = pd.read_sql_query("SELECT * FROM invoices ORDER BY period ASC", conn)
        return df

    def save_invoice(self, inv: dict) -> None:
        """Zapisuje lub aktualizuje fakturę w bazie SQLite."""
        # Synchronizacja sumy i stref exportu
        exp_t1 = float(inv.get("export_t1_kwh", 0.0) or 0.0)
        exp_t2 = float(inv.get("export_t2_kwh", 0.0) or 0.0)
        exp_tot = float(inv.get("export_total_kwh", 0.0) or 0.0)
        if exp_tot == 0.0 and (exp_t1 > 0 or exp_t2 > 0):
            exp_tot = exp_t1 + exp_t2
        elif exp_tot == 0.0 and "export_kwh" in inv:
            exp_tot = float(inv["export_kwh"] or 0.0)

        inv["export_t1_kwh"] = exp_t1
        inv["export_t2_kwh"] = exp_t2
        inv["export_total_kwh"] = exp_tot
        inv["export_kwh"] = exp_tot

        cols = [
            "period", "invoice_number", "import_t1_kwh", "import_t2_kwh", "import_total_kwh",
            "export_t1_kwh", "export_t2_kwh", "export_total_kwh", "export_kwh",
            "price_t1_pln", "price_t2_pln", "rate_quality_pln",
            "rate_network_var_t1_pln", "rate_network_var_t2_pln", "rate_oze_pln", "rate_cogen_pln",
            "fee_transition_pln", "fee_network_fixed_pln", "fee_power_pln", "fee_subscription_pln",
            "discount_10pct_energy_pln", "discount_10pct_dist_pln", "discount_10pct_pln", "fixed_fees_pln",
            "rcem_rate_pln", "deposit_assigned_pln", "deposit_settled_pln", "deposit_left_pln",
            "vat_rate_pct", "total_net_pln", "vat_amount_pln", "total_due_pln", "notes"
        ]
        params = {}
        for c in cols:
            val = inv.get(c)
            if val is None:
                params[c] = "" if c in ["period", "invoice_number", "notes"] else 0.0
            else:
                params[c] = str(val).strip() if c in ["period", "invoice_number", "notes"] else float(val)

        col_str = ", ".join(cols)
        placeholder_str = ", ".join([f":{c}" for c in cols])
        sql = f"INSERT OR REPLACE INTO invoices ({col_str}) VALUES ({placeholder_str})"
        with self.get_connection() as conn:
            conn.execute(sql, params)
            conn.commit()

    def delete_invoice(self, period: str) -> None:
        """Usuwa fakturę dla podanego okresu."""
        with self.get_connection() as conn:
            conn.execute("DELETE FROM invoices WHERE period = ?", (period,))
            conn.commit()

    def delete_invoice_by_number(self, invoice_number: str) -> None:
        """Usuwa całą fakturę wielomiesięczną po jej numerze."""
        with self.get_connection() as conn:
            conn.execute("DELETE FROM invoice_headers WHERE invoice_number = ?", (invoice_number,))
            conn.execute("DELETE FROM invoice_items WHERE invoice_number = ?", (invoice_number,))
            conn.execute("DELETE FROM invoices WHERE invoice_number = ?", (invoice_number,))
            conn.commit()

    def save_invoice_items(
        self,
        invoice_number: str,
        period_start: str,
        period_end: str,
        items: list[dict],
        summary: dict,
    ) -> None:
        """Zapisuje pozycje faktury, nagłówek oraz agreguje podsumowania per miesiąc."""
        with self.get_connection() as conn:
            # 1. Zapisz lub zaktualizuj nagłówek faktury
            conn.execute(
                """
                INSERT OR REPLACE INTO invoice_headers (
                    invoice_number, period_start, period_end, total_net_pln,
                    vat_amount_pln, total_due_pln, deposit_settled_pln,
                    deposit_left_pln, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invoice_number,
                    period_start,
                    period_end,
                    float(summary.get("total_net_pln", 0.0) or 0.0),
                    float(summary.get("vat_amount_pln", 0.0) or 0.0),
                    float(summary.get("total_due_pln", 0.0) or 0.0),
                    float(summary.get("deposit_settled_pln", 0.0) or 0.0),
                    float(summary.get("deposit_left_pln", 0.0) or 0.0),
                    str(summary.get("notes", "") or ""),
                ),
            )

            # 2. Usuń stare pozycje dla tego numeru faktury
            conn.execute("DELETE FROM invoice_items WHERE invoice_number = ?", (invoice_number,))

            # 3. Wstaw nowe pozycje
            for it in items:
                conn.execute(
                    """
                    INSERT INTO invoice_items (
                        invoice_number, period, component, unit, quantity,
                        unit_price_net, total_net, vat_pct
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        invoice_number,
                        it.get("period", period_start),
                        it.get("component", ""),
                        it.get("unit", ""),
                        float(it.get("quantity", 0.0) or 0.0),
                        float(it.get("unit_price_net", 0.0) or 0.0),
                        float(it.get("total_net", 0.0) or 0.0),
                        float(it.get("vat_pct", 23.0) or 23.0),
                    ),
                )
            conn.commit()

        # 4. Agreguj dane per miesiąc i zapisz do tabeli invoices
        periods_set = {it.get("period") for it in items if it.get("period")}
        if not periods_set and period_start:
            periods_set = {period_start}

        for m_period in sorted(periods_set):
            m_items = [it for it in items if it.get("period") == m_period]
            inv_row = {
                "period": m_period,
                "invoice_number": invoice_number,
                "vat_rate_pct": float(summary.get("vat_rate_pct", 23.0) or 23.0),
                "notes": str(summary.get("notes", "") or ""),
            }

            m_net_total = 0.0
            m_vat_total = 0.0
            for it in m_items:
                comp = str(it.get("component", "")).lower()
                qty = float(it.get("quantity", 0.0) or 0.0)
                price = float(it.get("unit_price_net", 0.0) or 0.0)
                tot_net = float(it.get("total_net", 0.0) or 0.0)
                vat_p = float(it.get("vat_pct", 23.0) or 23.0)
                m_net_total += tot_net
                m_vat_total += round(tot_net * vat_p / 100.0, 2)

                if "energia" in comp and "dzien" in comp:
                    inv_row["import_t1_kwh"] = qty
                    inv_row["price_t1_pln"] = price
                elif "energia" in comp and "noc" in comp:
                    inv_row["import_t2_kwh"] = qty
                    inv_row["price_t2_pln"] = price
                elif "jakościow" in comp:
                    inv_row["rate_quality_pln"] = price
                elif "sieciowa zmienna" in comp and "dzien" in comp:
                    inv_row["rate_network_var_t1_pln"] = price
                elif "sieciowa zmienna" in comp and "noc" in comp:
                    inv_row["rate_network_var_t2_pln"] = price
                elif "oze" in comp:
                    inv_row["rate_oze_pln"] = price
                elif "kogenera" in comp:
                    inv_row["rate_cogen_pln"] = price
                elif "przejściow" in comp:
                    inv_row["fee_transition_pln"] = tot_net if qty <= 1 else price
                elif "sieciowa stała" in comp:
                    inv_row["fee_network_fixed_pln"] = tot_net if qty <= 1 else price
                elif "mocow" in comp:
                    inv_row["fee_power_pln"] = tot_net if qty <= 1 else price
                elif "abonament" in comp:
                    inv_row["fee_subscription_pln"] = tot_net if qty <= 1 else price
                elif "upust" in comp and "obrót" in comp:
                    inv_row["discount_10pct_energy_pln"] = abs(tot_net)
                elif "upust" in comp and "dystryb" in comp:
                    inv_row["discount_10pct_dist_pln"] = abs(tot_net)
                elif "wprowadzenie" in comp and "dzien" in comp:
                    inv_row["export_t1_kwh"] = qty
                elif "wprowadzenie" in comp and "noc" in comp:
                    inv_row["export_t2_kwh"] = qty
                elif "depozyt" in comp:
                    inv_row["deposit_settled_pln"] = abs(tot_net)

            imp_t1 = float(inv_row.get("import_t1_kwh", 0.0) or 0.0)
            imp_t2 = float(inv_row.get("import_t2_kwh", 0.0) or 0.0)
            inv_row["import_total_kwh"] = imp_t1 + imp_t2
            inv_row["total_net_pln"] = round(m_net_total, 2)
            inv_row["vat_amount_pln"] = round(m_vat_total, 2)

            if m_period == period_end:
                inv_row["total_due_pln"] = float(summary.get("total_due_pln", 0.0) or 0.0)
                inv_row["deposit_settled_pln"] = float(summary.get("deposit_settled_pln", 0.0) or 0.0)
                inv_row["deposit_left_pln"] = float(summary.get("deposit_left_pln", 0.0) or 0.0)
            else:
                inv_row["total_due_pln"] = 0.0

            self.save_invoice(inv_row)

    def load_invoice_items(self, invoice_number: str) -> list[dict]:
        """Wczytuje listę pozycji dla podanego numeru faktury."""
        with self.get_connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                "SELECT * FROM invoice_items WHERE invoice_number = ? ORDER BY period ASC, id ASC",
                (invoice_number,),
            )
            return [dict(r) for r in cur.fetchall()]

    def load_invoice_header(self, invoice_number: str) -> Optional[dict]:
        """Wczytuje nagłówek faktury o podanym numerze."""
        with self.get_connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT * FROM invoice_headers WHERE invoice_number = ?", (invoice_number,))
            row = cur.fetchone()
            return dict(row) if row else None

    def get_closest_previous_invoice(self, period: Optional[str] = None) -> Optional[dict]:
        """Zwraca dane najbliższej wcześniejszej faktury przed podanym okresem (lub ostatniej dostępnej)."""
        with self.get_connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            if period:
                cur.execute(
                    "SELECT * FROM invoices WHERE period < ? ORDER BY period DESC LIMIT 1",
                    (period,),
                )
                row = cur.fetchone()
                if row:
                    return dict(row)
            cur.execute("SELECT * FROM invoices ORDER BY period DESC LIMIT 1")
            row = cur.fetchone()
            if row:
                return dict(row)
        return None

    def get_summary_stats(self) -> dict[str, any]:
        """Zwraca podstawowe statystyki liczby rekordów i zakresów dat w bazie."""
        stats = {}
        with self.get_connection() as conn:
            cur = conn.cursor()
            for tbl in ["meter_readings", "pv_production", "pse_prices", "energy_balance", "invoices"]:
                try:
                    cur.execute(f"SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM {tbl}")
                    count, min_t, max_t = cur.fetchone()
                    stats[tbl] = {"count": count, "min": min_t, "max": max_t}
                except sqlite3.OperationalError:
                    stats[tbl] = {"count": 0, "min": None, "max": None}
        return stats


if __name__ == "__main__":
    db = DatabaseManager()
    res = db.import_all()
    print("Zakończono import do bazy danych energy_data.db:")
    for k, v in res.items():
        print(f" - {k}: {v:,} wierszy")
    print("\nPodsumowanie zawartości bazy:")
    for tbl, info in db.get_summary_stats().items():
        print(f" - {tbl}: {info['count']:,} wierszy ({info['min']} do {info['max']})")
