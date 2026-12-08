"""Kompleksowa analiza danych produkcji PV, napięć sieciowych, bilansu i przerw w zasilaniu.

Analizuje:
- 45 miesięcy produkcji stacji (2023 - 2026)
- Parametry jakości sieci z falownika oraz licznika F&F
- Wykrywanie zaników zasilania sieciowego (blackoutów) na podstawie przerw w rejestracji F&F
"""

from __future__ import annotations

import glob
import os
import matplotlib.pyplot as plt
import pandas as pd


def analyze_station_data(station_dir: str = "data_solarman/station_reports") -> pd.DataFrame:
    """Analizuje 45 miesięcy produkcji stacji (2023-2026)."""
    files = sorted(glob.glob(os.path.join(station_dir, "station_*.xlsx")))
    monthly_data = []

    for f in files:
        fname = os.path.basename(f)
        parts = fname.replace(".xlsx", "").split("_")
        year, month = int(parts[1]), int(parts[2])
        try:
            df = pd.read_excel(f)
            if df.empty or "Moc produkcyjna(W)" not in df.columns:
                continue
            power = df["Moc produkcyjna(W)"].fillna(0.0).clip(lower=0.0, upper=4500.0)
            energy_kwh = (power * (5.0 / 60.0)).sum() / 1000.0
            peak_w = power.max()

            monthly_data.append({
                "period": f"{year}-{month:02d}",
                "year": year,
                "month": month,
                "energy_kwh": round(energy_kwh, 1),
                "peak_power_w": round(peak_w, 1),
                "samples": len(df),
            })
        except Exception as e:
            print(f"Błąd analizy {fname}: {e}")

    return pd.DataFrame(monthly_data)


def analyze_device_telemetry(device_dir: str = "data_solarman/device_reports") -> dict:
    """Analizuje próbki parametrów elektrycznych falownika (napięcia, moc)."""
    files = sorted(glob.glob(os.path.join(device_dir, "device_*.csv")))
    dfs = [pd.read_csv(f) for f in files]
    df = pd.concat(dfs, ignore_index=True)
    df["timestamp"] = pd.to_datetime(df["Zaktualizowany czas"])
    df = df.sort_values("timestamp").drop_duplicates(subset=["timestamp"]).reset_index(drop=True)

    v_cols = [c for c in df.columns if "Napięcie AC" in c]
    stats_v = df[v_cols].describe().round(1)

    over_253 = (df[v_cols] > 253.0).any(axis=1)
    over_count = int(over_253.sum())
    over_pct = round(float(over_253.mean() * 100.0), 2)

    return {
        "df": df,
        "total_records": len(df),
        "date_min": df["timestamp"].min(),
        "date_max": df["timestamp"].max(),
        "voltage_stats": stats_v,
        "overvoltage_count": over_count,
        "overvoltage_pct": over_pct,
    }


def detect_power_outages(ff_csv_path: str = "FF/ff_cleaned_15min.csv", threshold_minutes: float = 30.0) -> pd.DataFrame:
    """Wykrywa zaniki zasilania (brak zasilania licznika F&F) na podstawie przerw czasowych."""
    if not os.path.exists(ff_csv_path):
        return pd.DataFrame()

    df = pd.read_csv(ff_csv_path)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp").reset_index(drop=True)

    df["diff_min"] = df["timestamp"].diff().dt.total_seconds() / 60.0
    df["delta_import_wh"] = df["import_total_wh"].diff()

    # Luki w danych powyżej progu oznaczają brak transmisji
    outages = df[df["diff_min"] > threshold_minutes][["timestamp", "diff_min", "delta_import_wh"]].copy()
    outages["start"] = outages["timestamp"] - pd.to_timedelta(outages["diff_min"], unit="m")
    outages["duration_hours"] = (outages["diff_min"] / 60.0).round(2)
    outages["delta_imp_kwh"] = (outages["delta_import_wh"].fillna(0.0) / 1000.0).round(2)

    # Klasyfikacja: przyrost energii wskazuje na działanie prądu bez internetu
    def classify_gap(row) -> str:
        # Przy braku prądu dom nie zużywa energii (< 0.3 kWh na przerwę)
        if row["delta_imp_kwh"] > 0.4:
            return "Brak internetu (prąd działał)"
        return "Rzeczywisty blackout (brak prądu)"

    outages["typ_zdarzenia"] = outages.apply(classify_gap, axis=1)
    outages = outages.rename(columns={"timestamp": "end"}).sort_values("diff_min", ascending=False).reset_index(drop=True)
    return outages


def generate_analysis_plots(
    df_monthly: pd.DataFrame,
    dev_info: dict,
    outages_df: pd.DataFrame,
    output_img: str = "analiza_energii.png",
) -> str:
    """Tworzy planszę 3 wykresów analitycznych."""
    fig, axes = plt.subplots(3, 1, figsize=(12, 10))
    fig.subplots_adjust(hspace=0.35, top=0.94, bottom=0.08, left=0.08, right=0.95)

    # 1. Produkcja miesięczna (2023 - 2026)
    ax1 = axes[0]
    ax1.bar(range(len(df_monthly)), df_monthly["energy_kwh"], color="#2b6cb0", alpha=0.85, width=0.7)
    ax1.set_xticks(range(0, len(df_monthly), 3))
    ax1.set_xticklabels(df_monthly["period"].iloc[::3], rotation=45, ha="right", fontsize=8)
    ax1.set_ylabel("Energia [kWh]")
    ax1.set_title("Miesięczna produkcja energii fotowoltaicznej (2023 - 2026)", fontsize=11, fontweight="bold")
    ax1.grid(True, linestyle=":", alpha=0.5)

    # 2. Rozkład sezonowy według miesięcy (Średnia wieloletnia)
    ax2 = axes[1]
    seasonal = df_monthly.groupby("month")["energy_kwh"].mean()
    months_names = ["Sty", "Lut", "Mar", "Kwi", "Maj", "Cze", "Lip", "Sie", "Wrz", "Paź", "Lis", "Gru"]
    ax2.plot(seasonal.index, seasonal.values, marker="o", color="#2f855a", lw=2, label="Średnia produkcja miesięczna")
    ax2.set_xticks(range(1, 13))
    ax2.set_xticklabels(months_names)
    ax2.set_ylabel("Średnia energia [kWh]")
    ax2.set_title("Sezonowość produkcji energii (średnia z lat 2023 - 2026)", fontsize=11, fontweight="bold")
    ax2.grid(True, linestyle=":", alpha=0.5)
    ax2.legend()

    # 3. Napięcia AC faz R, S, T i granica 253V
    ax3 = axes[2]
    df_dev = dev_info["df"]
    v_cols = [c for c in df_dev.columns if "Napięcie AC" in c]
    df_dev_1h = df_dev.set_index("timestamp")[v_cols].resample("1h").mean().reset_index()
    colors = ["#e53e3e", "#dd6b20", "#3182ce"]
    labels = ["Faza L1 (R)", "Faza L2 (S)", "Faza L3 (T)"]

    for col, col_c, lbl in zip(v_cols, colors, labels):
        ax3.plot(df_dev_1h["timestamp"], df_dev_1h[col], label=lbl, color=col_c, alpha=0.7, lw=1.0)

    ax3.axhline(253.0, color="red", linestyle="--", lw=1.5, label="Limit normy 253V (wyłączenie falownika)")
    ax3.set_ylabel("Napięcie [V]")
    ax3.set_title("Przebieg napięć fazowych AC w sieci (maj - październik 2026)", fontsize=11, fontweight="bold")
    ax3.grid(True, linestyle=":", alpha=0.5)
    ax3.legend(loc="lower left", fontsize=8)

    plt.savefig(output_img, dpi=120)
    plt.close()
    print(f"[WYKRES] Zapisano zestaw wykresów: {output_img}")
    return output_img


def main():
    print("=== ROZPOCZĘCIE ANALIZY DANYCH ===")
    df_monthly = analyze_station_data()
    dev_info = analyze_device_telemetry()
    outages = detect_power_outages()

    tot_kwh = df_monthly["energy_kwh"].sum()
    print(f"\n1. Produkcja całkowita PV: {tot_kwh:,.1f} kWh ({tot_kwh/1000:.2f} MWh)")
    print(f"2. Liczba miesięcy z danymi: {len(df_monthly)}")

    print(f"\n3. Jakość sieci (Solarman):")
    print(f"   Przekroczenia limitu 253V: {dev_info['overvoltage_count']} zdarzeń ({dev_info['overvoltage_pct']}%)")

    if not outages.empty:
        tot_outage_h = outages["duration_hours"].sum()
        vc = outages["typ_zdarzenia"].value_counts()
        print(f"\n4. Niezawodność i ciągłość rejestracji (Licznik F&F):")
        print(f"   Liczba wykrytych przerw w danych (>30 min): {len(outages)} (łącznie: {tot_outage_h:.1f} h)")
        for typ, count in vc.items():
            sub_h = outages[outages["typ_zdarzenia"] == typ]["duration_hours"].sum()
            print(f"   - {typ}: {count} zdarzeń ({sub_h:.1f} godzin)")
        outages.to_csv("analiza_zanikow_zasilania.csv", index=False)
        print("   Zapisano szczegółowy rejestr: analiza_zanikow_zasilania.csv")

    df_monthly.to_csv("analiza_miesieczna_pv.csv", index=False)
    generate_analysis_plots(df_monthly, dev_info, outages, "analiza_energii.png")


if __name__ == "__main__":
    main()
