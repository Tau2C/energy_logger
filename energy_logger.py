"""Skrypt rejestratora energii (Energy Logger).

Pobiera dane pomiarowe z licznika trójfazowego F&F przez REST API
(get_total_energy oraz get_current_parameters) i zapisuje je do pliku CSV.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import os
import sys
import time
from typing import Any, Dict, Optional
import requests


CSV_FIELDNAMES = [
    "timestamp",
    "import_l1_wh",
    "import_l2_wh",
    "import_l3_wh",
    "import_total_wh",
    "export_l1_wh",
    "export_l2_wh",
    "export_l3_wh",
    "export_total_wh",
    "power_l1_w",
    "power_l2_w",
    "power_l3_w",
    "power_total_w",
    "voltage_l1_v",
    "voltage_l2_v",
    "voltage_l3_v",
    "current_l1_a",
    "current_l2_a",
    "current_l3_a",
    "power_factor_l1",
    "power_factor_l2",
    "power_factor_l3",
    "frequency_hz",
    "pv_power_w",
    "pv_energy_wh",
]


class EnergyMeterClient:
    """Klient komunikacji HTTP REST API z licznikiem energii F&F."""

    def __init__(self, base_url: str = "http://192.168.0.48", key: str = "0000", timeout: float = 4.0):
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.timeout = timeout
        self.session = requests.Session()

    def get_total_energy(self) -> Dict[str, Any]:
        """Pobiera skumulowane liczniki energii czynnej i biernej."""
        url = f"{self.base_url}/{self.key}/get_total_energy"
        resp = self.session.get(url, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "ok":
            raise RuntimeError(f"Odpowiedź urządzenia: {data}")
        return data

    def get_current_parameters(self) -> Dict[str, Any]:
        """Pobiera bieżące parametry elektryczne (moc, napięcie, prąd, f, cos_fi)."""
        url = f"{self.base_url}/{self.key}/get_current_parameters"
        resp = self.session.get(url, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "ok":
            raise RuntimeError(f"Odpowiedź urządzenia: {data}")
        return data

    def fetch_combined_reading(self) -> Dict[str, Any]:
        """Pobiera i łączy dane całkowitej energii oraz parametrów bieżących."""
        now = datetime.datetime.now().isoformat(timespec="seconds")
        energy_data = self.get_total_energy()
        param_data = self.get_current_parameters()

        imp = energy_data.get("active_energy_import", [0.0, 0.0, 0.0])
        exp = energy_data.get("active_energy_export", [0.0, 0.0, 0.0])
        pwr = param_data.get("power_active", [0.0, 0.0, 0.0])
        vol = param_data.get("voltage", [0.0, 0.0, 0.0])
        cur = param_data.get("current", [0.0, 0.0, 0.0])
        p_f = param_data.get("power_factor", [0.0, 0.0, 0.0])
        frq = param_data.get("frequency", [50.0, 50.0, 50.0])

        total_imp = sum(imp)
        total_exp = sum(exp)
        total_pwr = sum(pwr)
        avg_frq = sum(frq) / len(frq) if frq else 50.0

        pv_power_w = 0.0
        pv_energy_wh = 0.0

        return {
            "timestamp": now,
            "import_l1_wh": imp[0] if len(imp) > 0 else 0.0,
            "import_l2_wh": imp[1] if len(imp) > 1 else 0.0,
            "import_l3_wh": imp[2] if len(imp) > 2 else 0.0,
            "import_total_wh": total_imp,
            "export_l1_wh": exp[0] if len(exp) > 0 else 0.0,
            "export_l2_wh": exp[1] if len(exp) > 1 else 0.0,
            "export_l3_wh": exp[2] if len(exp) > 2 else 0.0,
            "export_total_wh": total_exp,
            "power_l1_w": pwr[0] if len(pwr) > 0 else 0.0,
            "power_l2_w": pwr[1] if len(pwr) > 1 else 0.0,
            "power_l3_w": pwr[2] if len(pwr) > 2 else 0.0,
            "power_total_w": round(total_pwr, 2),
            "voltage_l1_v": vol[0] if len(vol) > 0 else 0.0,
            "voltage_l2_v": vol[1] if len(vol) > 1 else 0.0,
            "voltage_l3_v": vol[2] if len(vol) > 2 else 0.0,
            "current_l1_a": cur[0] if len(cur) > 0 else 0.0,
            "current_l2_a": cur[1] if len(cur) > 1 else 0.0,
            "current_l3_a": cur[2] if len(cur) > 2 else 0.0,
            "power_factor_l1": p_f[0] if len(p_f) > 0 else 0.0,
            "power_factor_l2": p_f[1] if len(p_f) > 1 else 0.0,
            "power_factor_l3": p_f[2] if len(p_f) > 2 else 0.0,
            "frequency_hz": round(avg_frq, 3),
            "pv_power_w": pv_power_w,
            "pv_energy_wh": pv_energy_wh,
        }


def append_reading_to_csv(filepath: str, reading: Dict[str, Any]) -> None:
    """Dopisuje rekord pomiarowy do pliku CSV (zapis nagłówka przy braku pliku)."""
    file_exists = os.path.exists(filepath) and os.path.getsize(filepath) > 0
    with open(filepath, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDNAMES)
        if not file_exists:
            writer.writeheader()
        writer.writerow(reading)


def run_logger(
    base_url: str = "http://192.168.0.48",
    interval: float = 10.0,
    output_file: str = "energy_log.csv",
    max_records: Optional[int] = None,
) -> None:
    """Główna pętla rejestratora."""
    client = EnergyMeterClient(base_url=base_url)
    print(f"[LOGGER] Rozpoczęto rejestrację z: {base_url}")
    print(f"[LOGGER] Plik docelowy: {output_file}, interwał: {interval}s")

    count = 0
    try:
        while True:
            try:
                reading = client.fetch_combined_reading()
                append_reading_to_csv(output_file, reading)
                count += 1
                ts = reading["timestamp"]
                p_tot = reading["power_total_w"]
                imp_kwh = reading["import_total_wh"] / 1000.0
                exp_kwh = reading["export_total_wh"] / 1000.0
                print(
                    f"[{ts}] #{count:04d} | Moc: {p_tot:7.1f} W | "
                    f"Import: {imp_kwh:8.2f} kWh | Export: {exp_kwh:8.2f} kWh"
                )
            except requests.RequestException as e:
                print(f"[BŁĄD POŁĄCZENIA] {e}", file=sys.stderr)
            except Exception as e:
                print(f"[BŁĄD] {e}", file=sys.stderr)

            if max_records is not None and count >= max_records:
                print(f"[LOGGER] Osiągnięto limit {max_records} rekordów. Zakończenie.")
                break

            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n[LOGGER] Zatrzymano na żądanie użytkownika.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Rejestrator danych z licznika energii F&F FOX")
    parser.add_argument("--host", default="http://192.168.0.48", help="Adres IP licznika")
    parser.add_argument("--interval", "-i", type=float, default=10.0, help="Interwał próbkowania w sekundach")
    parser.add_argument("--output", "-o", default="energy_log.csv", help="Ścieżka do pliku wyjściowego CSV")
    parser.add_argument("--max-records", "-n", type=int, default=None, help="Maksymalna liczba pomiarów")
    args = parser.parse_args()

    run_logger(
        base_url=args.host,
        interval=args.interval,
        output_file=args.output,
        max_records=args.max_records,
    )


if __name__ == "__main__":
    main()
