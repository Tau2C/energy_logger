"""Generator syntetycznych danych historycznych profilu PV i zużycia domowego.

Generuje realistyczne szeregi czasowe (domyślnie 14 dni z krokiem 15 minut)
zawierające profile produkcji PV, poboru energii, bilansu sieci oraz liczników Wh.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import math
import random
from typing import List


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


def simulate_household_load(dt: datetime.datetime) -> float:
    """Symuluje chwilowe zapotrzebowanie domu na moc czynną w watach."""
    hour = dt.hour + dt.minute / 60.0
    # Bazowe tło
    base = 250.0 + random.uniform(-30, 40)

    # Szczyt poranny (6:30 - 8:30)
    if 6.5 <= hour <= 8.5:
        base += 900.0 * math.sin((hour - 6.5) / 2.0 * math.pi) + random.uniform(0, 400)
    # Dzienna aktywność (11:00 - 15:00)
    elif 11.0 <= hour <= 15.0:
        base += 400.0 + random.uniform(0, 300)
    # Szczyt wieczorny (17:00 - 22:30)
    elif 17.0 <= hour <= 22.5:
        base += 1400.0 * math.sin((hour - 17.0) / 5.5 * math.pi) + random.uniform(0, 800)

    # Sporadyczne załączenie dużego odbiornika (pralka/zmywarka/czajnik)
    if random.random() < 0.05:
        base += random.uniform(1200, 2000)

    return max(100.0, base)


def simulate_pv_power(dt: datetime.datetime, pv_kwp: float, day_cloud_factor: float) -> float:
    """Symuluje chwilową moc instalacji fotowoltaicznej w watach."""
    hour = dt.hour + dt.minute / 60.0
    sunrise = 5.5
    sunset = 20.0

    if not (sunrise <= hour <= sunset):
        return 0.0

    # Krzywa nasłonecznienia (dzwon słońca)
    solar_factor = math.sin((hour - sunrise) / (sunset - sunrise) * math.pi) ** 1.5
    max_w = pv_kwp * 1000.0

    # Wpływ chmur i chwilowych wahań
    noise = random.uniform(0.85, 1.05)
    power = max_w * solar_factor * day_cloud_factor * noise
    return max(0.0, min(power, max_w * 1.05))


def generate_sample_dataset(
    days: int = 14,
    step_minutes: int = 15,
    pv_kwp: float = 5.0,
    output_file: str = "sample_history.csv",
    seed: int = 42,
) -> str:
    """Generuje plik CSV ze sztucznym, realistycznym przebiegiem pomiarów."""
    random.seed(seed)
    end_time = datetime.datetime.now().replace(minute=0, second=0, microsecond=0)
    start_time = end_time - datetime.timedelta(days=days)

    step_delta = datetime.timedelta(minutes=step_minutes)
    delta_hours = step_minutes / 60.0

    # Liczniki początkowe Wh
    cum_import_wh = 6500000.0
    cum_export_wh = 9000000.0
    cum_pv_wh = 12000000.0

    curr = start_time
    rows: List[dict] = []

    # Czynniki zachmurzenia dla poszczególnych dni (0.2 = pochmurno, 1.0 = bezchmurnie)
    day_factors = {
        (start_time + datetime.timedelta(days=i)).date(): random.choice([0.95, 0.9, 0.75, 0.4, 0.85, 0.98, 0.3])
        for i in range(days + 2)
    }

    while curr <= end_time:
        day_factor = day_factors.get(curr.date(), 0.85)
        pv_w = simulate_pv_power(curr, pv_kwp, day_factor)
        load_w = simulate_household_load(curr)

        # Bilans z siecią
        net_w = load_w - pv_w
        if net_w > 0:
            grid_import_w = net_w
            grid_export_w = 0.0
        else:
            grid_import_w = 0.0
            grid_export_w = -net_w

        # Przyrost energii w przedziale
        cum_import_wh += grid_import_w * delta_hours
        cum_export_wh += grid_export_w * delta_hours
        cum_pv_wh += pv_w * delta_hours

        # Podział mocy na fazy (z lekką asymetrią)
        p_tot_sign = grid_import_w - grid_export_w
        p_l1 = p_tot_sign * 0.35 + random.uniform(-15, 15)
        p_l2 = p_tot_sign * 0.33 + random.uniform(-15, 15)
        p_l3 = p_tot_sign - (p_l1 + p_l2)

        v_l1 = 230.0 + random.uniform(-3, 3) + (2.0 if grid_export_w > 2000 else 0)
        v_l2 = 231.0 + random.uniform(-3, 3)
        v_l3 = 229.5 + random.uniform(-3, 3)

        curr_l1 = abs(p_l1) / v_l1
        curr_l2 = abs(p_l2) / v_l2
        curr_l3 = abs(p_l3) / v_l3

        row = {
            "timestamp": curr.strftime("%Y-%m-%d %H:%M:%S"),
            "import_l1_wh": round(cum_import_wh * 0.32, 1),
            "import_l2_wh": round(cum_import_wh * 0.34, 1),
            "import_l3_wh": round(cum_import_wh * 0.34, 1),
            "import_total_wh": round(cum_import_wh, 1),
            "export_l1_wh": round(cum_export_wh * 0.38, 1),
            "export_l2_wh": round(cum_export_wh * 0.32, 1),
            "export_l3_wh": round(cum_export_wh * 0.30, 1),
            "export_total_wh": round(cum_export_wh, 1),
            "power_l1_w": round(p_l1, 1),
            "power_l2_w": round(p_l2, 1),
            "power_l3_w": round(p_l3, 1),
            "power_total_w": round(p_tot_sign, 1),
            "voltage_l1_v": round(v_l1, 1),
            "voltage_l2_v": round(v_l2, 1),
            "voltage_l3_v": round(v_l3, 1),
            "current_l1_a": round(curr_l1, 2),
            "current_l2_a": round(curr_l2, 2),
            "current_l3_a": round(curr_l3, 2),
            "power_factor_l1": 0.85,
            "power_factor_l2": 0.88,
            "power_factor_l3": 0.91,
            "frequency_hz": round(50.0 + random.uniform(-0.04, 0.04), 3),
            "pv_power_w": round(pv_w, 1),
            "pv_energy_wh": round(cum_pv_wh, 1),
        }
        rows.append(row)
        curr += step_delta

    with open(output_file, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)

    print(f"[GENERATOR] Utworzono {len(rows)} wierszy w {output_file} ({days} dni, krok {step_minutes} min)")
    return output_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Generator syntetycznych danych pomiarowych PV i licznika")
    parser.add_argument("--days", "-d", type=int, default=14, help="Liczba dni do wygenerowania")
    parser.add_argument("--step-minutes", "-s", type=int, default=15, help="Krok czasowy w minutach")
    parser.add_argument("--pv-kwp", type=float, default=5.0, help="Moc instalacji PV w kWp")
    parser.add_argument("--output", "-o", default="sample_history.csv", help="Nazwa pliku wyjściowego CSV")
    args = parser.parse_args()

    generate_sample_dataset(
        days=args.days,
        step_minutes=args.step_minutes,
        pv_kwp=args.pv_kwp,
        output_file=args.output,
    )


if __name__ == "__main__":
    main()
