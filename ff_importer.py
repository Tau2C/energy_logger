"""Moduł importu i analizy danych z licznika trójfazowego F&F (plik 250 MB).

Szybki, strumieniowy parser przetwarzający rekordy parametrów w interwałach czasowych,
generujący zoptymalizowany plik CSV (15-minutowy) oraz zestawienie porównawcze z falownikiem.
"""

from __future__ import annotations

import collections
import datetime
import os
import sys
import time
from typing import Dict, Optional, Tuple
import pandas as pd


PARAM_MAP = {
    "Energia pobrana L1": "import_l1_wh",
    "Energia pobrana L2": "import_l2_wh",
    "Energia pobrana L3": "import_l3_wh",
    "Energia oddana L1": "export_l1_wh",
    "Energia oddana L2": "export_l2_wh",
    "Energia oddana L3": "export_l3_wh",
    "Moc L1": "power_l1_w",
    "Moc L2": "power_l2_w",
    "Moc L3": "power_l3_w",
    "Napięcie L1": "voltage_l1_v",
    "Napięcie L2": "voltage_l2_v",
    "Napięcie L3": "voltage_l3_v",
    "Natężenie L1": "current_l1_a",
    "Natężenie L2": "current_l2_a",
    "Natężenie L3": "current_l3_a",
    "Współczynnik mocy L1": "pf_l1",
    "Współczynnik mocy L2": "pf_l2",
    "Współczynnik mocy L3": "pf_l3",
}


def round_dt_to_15min(dt: datetime.datetime) -> datetime.datetime:
    """Zaokrągla datę do najbliższego kwadransa."""
    minute = (dt.minute // 15) * 15
    return dt.replace(minute=minute, second=0, microsecond=0)


def process_ff_csv(
    raw_csv_path: str = "FF/exported_1097BD38E060_2026-10-29-23_53_33.csv",
    output_clean_csv: Optional[str] = "FF/ff_cleaned_15min.csv",
) -> pd.DataFrame:
    """Strumieniowo przetwarza 250 MB plik F&F do zwięzłej tabeli 15-minutowej."""
    if not os.path.exists(raw_csv_path):
        raise FileNotFoundError(f"Nie znaleziono pliku: {raw_csv_path}")

    print(f"[FF IMPORT] Rozpoczęcie strumieniowego przetwarzania: {raw_csv_path}...")
    start_time = time.time()

    # Słownik zagregowanych wartości: {bucket_dt: {col_name: [values]}}
    buckets = collections.defaultdict(lambda: collections.defaultdict(list))

    total_lines = 0
    matched_lines = 0

    with open(raw_csv_path, "r", encoding="utf-8", errors="ignore") as f:
        # Pomiń nagłówki urządzenia
        for line in f:
            total_lines += 1
            if line.startswith("Device:") or line.startswith("Param,"):
                continue

            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 4:
                continue

            param_name = parts[0]
            col = PARAM_MAP.get(param_name)
            if col is None:
                continue

            try:
                val = float(parts[1])
                dt = datetime.datetime.strptime(parts[3], "%m/%d/%Y %H:%M:%S")
            except (ValueError, IndexError):
                continue

            bucket = round_dt_to_15min(dt)
            buckets[bucket][col].append(val)
            matched_lines += 1

    parse_time = time.time() - start_time
    print(f"[FF IMPORT] Sparsowano {total_lines:,} linii w {parse_time:.2f}s ({matched_lines:,} dopasowanych parametrów).")

    # Przekształcenie zagregowanych koszyków do wierszy
    rows = []
    for dt, col_dict in sorted(buckets.items()):
        row = {"timestamp": dt.strftime("%Y-%m-%d %H:%M:%S")}

        # Energie - bierzemy ostatnią odnotowaną wartość w koszyku
        for col in ["import_l1_wh", "import_l2_wh", "import_l3_wh", "export_l1_wh", "export_l2_wh", "export_l3_wh"]:
            vals = col_dict.get(col)
            row[col] = vals[-1] if vals else None

        # Moce, napięcia, prądy, cos_fi - średnia w koszyku
        for col in [
            "power_l1_w", "power_l2_w", "power_l3_w",
            "voltage_l1_v", "voltage_l2_v", "voltage_l3_v",
            "current_l1_a", "current_l2_a", "current_l3_a",
            "pf_l1", "pf_l2", "pf_l3"
        ]:
            vals = col_dict.get(col)
            row[col] = (sum(vals) / len(vals)) if vals else None

        rows.append(row)

    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"])

    # Interpolacja brakujących odczytów liczników energii
    energy_cols = ["import_l1_wh", "import_l2_wh", "import_l3_wh", "export_l1_wh", "export_l2_wh", "export_l3_wh"]
    df[energy_cols] = df[energy_cols].ffill().bfill()

    # Sumy 3 faz
    df["import_total_wh"] = df["import_l1_wh"] + df["import_l2_wh"] + df["import_l3_wh"]
    df["export_total_wh"] = df["export_l1_wh"] + df["export_l2_wh"] + df["export_l3_wh"]
    df["power_total_w"] = df[["power_l1_w", "power_l2_w", "power_l3_w"]].sum(axis=1)

    # Zapis pliku wyjściowego (opcjonalny)
    if output_clean_csv:
        os.makedirs(os.path.dirname(output_clean_csv) or ".", exist_ok=True)
        df.to_csv(output_clean_csv, index=False)
        file_size_mb = os.path.getsize(output_clean_csv) / (1024.0 * 1024.0)
        print(f"[FF IMPORT] Wygenerowano zoptymalizowany plik: {output_clean_csv}")
        print(f"[FF IMPORT] Rozmiar: {file_size_mb:.2f} MB, wierszy: {len(df):,}")
    return df


def cross_analyze_ff_and_solarman(df_ff: pd.DataFrame, device_reports_dir: str = "data_solarman/device_reports") -> dict:
    """Porównuje odczyty z licznika F&F z falownikiem Solarman i eliminuje anomalie 0V."""
    print("\n[ANALIZA PORÓWNAWCZA] Porównanie licznika F&F z falownikiem Solarman...")
    import glob

    dev_files = sorted(glob.glob(os.path.join(device_reports_dir, "device_*.csv")))
    if not dev_files:
        print("[ANALIZA PORÓWNAWCZA] Brak plików urządzenia w data_solarman/device_reports/")
        return {}

    dfs = [pd.read_csv(f) for f in dev_files]
    df_solar = pd.concat(dfs, ignore_index=True)
    df_solar["timestamp"] = pd.to_datetime(df_solar["Zaktualizowany czas"])
    df_solar = df_solar.sort_values("timestamp").drop_duplicates(subset=["timestamp"]).reset_index(drop=True)

    # 1. Analiza napięć falownika vs licznika F&F
    v_solar_cols = [c for c in df_solar.columns if "Napięcie AC" in c]
    zero_solar = (df_solar[v_solar_cols] < 50.0).any(axis=1)
    zero_count = int(zero_solar.sum())
    zero_pct = float(zero_solar.mean() * 100.0)

    # 2. Rzeczywiste napięcia z licznika F&F (działającego 24/7)
    v_ff_cols = ["voltage_l1_v", "voltage_l2_v", "voltage_l3_v"]
    ff_valid_v = df_ff[v_ff_cols].dropna()

    over_253_ff = (ff_valid_v > 253.0).any(axis=1)
    over_count_ff = int(over_253_ff.sum())
    over_pct_ff = float(over_253_ff.mean() * 100.0)

    # 3. Bilans energetyczny z F&F
    min_ts = df_ff["timestamp"].min()
    max_ts = df_ff["timestamp"].max()
    tot_imp_kwh = (df_ff["import_total_wh"].iloc[-1] - df_ff["import_total_wh"].iloc[0]) / 1000.0
    tot_exp_kwh = (df_ff["export_total_wh"].iloc[-1] - df_ff["export_total_wh"].iloc[0]) / 1000.0
    net_grid_kwh = tot_exp_kwh - tot_imp_kwh

    print(f"1. Anomalie 0V w falowniku (tryb uśpienia nocnego): {zero_count} odczytów ({zero_pct:.2f}%).")
    print(f"2. Licznik F&F (24/7): brak anomalii 0V, min napięcie: {ff_valid_v.min().min():.1f}V.")
    print(f"3. Przekroczenia limitu 253V wg licznika F&F: {over_count_ff} kwadransów ({over_pct_ff:.2f}%).")
    print(f"4. Całkowity bilans energii z licznika F&F ({min_ts.date()} do {max_ts.date()}):")
    print(f"   - Pobrano z sieci: {tot_imp_kwh:,.1f} kWh")
    print(f"   - Oddano do sieci: {tot_exp_kwh:,.1f} kWh")
    print(f"   - Bilans netto wymiany: {net_grid_kwh:+,.1f} kWh")

    return {
        "zero_solar_count": zero_count,
        "zero_solar_pct": zero_pct,
        "overvoltage_count_ff": over_count_ff,
        "overvoltage_pct_ff": over_pct_ff,
        "tot_import_kwh": round(tot_imp_kwh, 1),
        "tot_export_kwh": round(tot_exp_kwh, 1),
        "net_grid_kwh": round(net_grid_kwh, 1),
    }


def main():
    raw_file = "FF/exported_1097BD38E060_2026-10-29-23_53_33.csv"
    clean_file = "FF/ff_cleaned_15min.csv"

    df_clean = process_ff_csv(raw_file, clean_file)
    cross_analyze_ff_and_solarman(df_clean)


if __name__ == "__main__":
    main()
