"""Pobieracz danych z chmury SolarmanPV z dynamiczną adaptacją tempa zapytań.

Funkcje:
- Adaptacyjny algorytm rate limitera (AdaptiveRateLimiter) zapobiegający spamowaniu serwera (kod 429)
- Automatyczne dostosowanie średniego bezpiecznego odstępu między zapytaniami
- Wykrywanie deautoryzacji (401/403) z zapytaniem o nowe cookie/token
- Wykładniczy backoff w razie odrzucenia pojedynczego żądania
- Zapis do osobnych folderów: data_solarman/device_reports/ i data_solarman/station_reports/
"""

from __future__ import annotations

import datetime
import json
import os
import sys
import time
from typing import Any, Dict, Optional
import requests

STATION_URL = "https://home.solarmanpv.com/maintain-s/station/report/export/3124934"
DEVICE_URL = "https://home.solarmanpv.com/device-s/report/export"
DEVICE_PARAMS_URL = "https://home.solarmanpv.com/device-s/report/device-params"

DIR_BASE = "data_solarman"
DIR_STATION = os.path.join(DIR_BASE, "station_reports")
DIR_DEVICE = os.path.join(DIR_BASE, "device_reports")
SESSION_FILE = "solarman_session.json"


class AdaptiveRateLimiter:
    """Adaptacyjny regulator odstępów czasowych między zapytaniami."""

    def __init__(self, initial_delay: float = 7.0, min_delay: float = 5.0, max_delay: float = 30.0):
        self.current_delay = initial_delay
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.consecutive_successes = 0
        self.last_request_time = 0.0

    def wait(self) -> None:
        """Czeka wymagany czas od poprzedniego zapytania."""
        now = time.time()
        elapsed = now - self.last_request_time
        needed = self.current_delay - elapsed
        if needed > 0:
            time.sleep(needed)
        self.last_request_time = time.time()

    def on_success(self) -> None:
        """Odnotowuje pomyślną odpowiedź (200 OK) i ewentualnie delikatnie przyspiesza."""
        self.consecutive_successes += 1
        if self.consecutive_successes >= 6:
            # Po 6 sukcesach próbujemy lekko skrócić czas (-0.2s)
            old_delay = self.current_delay
            self.current_delay = max(self.min_delay, self.current_delay - 0.2)
            if old_delay != self.current_delay:
                print(f"[TEMPO] Stabilne połączenie. Zmniejszono interwał do {self.current_delay:.1f}s")
            self.consecutive_successes = 0

    def on_rate_limit(self) -> None:
        """Reaguje na kod 429 zwiększając stały interwał między żądaniami."""
        self.consecutive_successes = 0
        self.current_delay = min(self.max_delay, self.current_delay + 2.0)
        print(f"[TEMPO] Wykryto limit 429. Zwiększono bezpieczny interwał do {self.current_delay:.1f}s")


class SolarmanDownloader:
    """Zarządza pobieraniem danych wstecz z SolarmanPV."""

    def __init__(self, token: str, cookie: str):
        self.token = token
        self.cookie = cookie
        self.rate_limiter = AdaptiveRateLimiter(initial_delay=7.0, min_delay=5.5)
        self.session = requests.Session()
        os.makedirs(DIR_STATION, exist_ok=True)
        os.makedirs(DIR_DEVICE, exist_ok=True)
        self._load_saved_session()

    def _load_saved_session(self) -> None:
        if os.path.exists(SESSION_FILE):
            try:
                with open(SESSION_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if data.get("token"):
                        self.token = data["token"]
                    if data.get("cookie"):
                        self.cookie = data["cookie"]
            except Exception:
                pass

    def _save_session(self) -> None:
        with open(SESSION_FILE, "w", encoding="utf-8") as f:
            json.dump({"token": self.token, "cookie": self.cookie}, f, indent=2)

    def _headers(self) -> Dict[str, str]:
        return {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:157.0) Gecko/20100101 Firefox/157.0",
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Authorization": f"Bearer {self.token}",
            "Cookie": self.cookie,
            "Origin": "https://home.solarmanpv.com",
            "Referer": "https://home.solarmanpv.com/plant/infos/exportdata",
        }

    def _prompt_for_reauth(self) -> None:
        print("\n" + "=" * 60, file=sys.stderr)
        print("[DEAUTH] Wykryto wygaśnięcie sesji Solarman (401/403/Brak uprawnień)!", file=sys.stderr)
        print("Wklej nowe dane sesji z przeglądarki.", file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        new_cookie = input("Nowe Cookie sesji (lub Enter aby pominąć): ").strip()
        if new_cookie:
            self.cookie = new_cookie
        new_token = input("Nowy token Bearer (lub Enter aby pominąć): ").strip()
        if new_token:
            self.token = new_token
        self._save_session()

    def post_with_backoff(self, url: str, payload: dict, max_retries: int = 5) -> Optional[requests.Response]:
        """Wykonuje żądanie z adaptacyjnym regulatorem i obsługą ponowień."""
        backoff = 4.0
        for attempt in range(1, max_retries + 1):
            self.rate_limiter.wait()
            try:
                resp = self.session.post(url, headers=self._headers(), json=payload, timeout=35)

                if resp.status_code in (401, 403) or "unauthorized" in resp.text.lower() or "token_invalid" in resp.text:
                    self._prompt_for_reauth()
                    continue

                if resp.status_code == 429:
                    self.rate_limiter.on_rate_limit()
                    print(f"[RETRY #{attempt}] Serwer zgłosił 429. Oczekiwanie {backoff:.1f}s...")
                    time.sleep(backoff)
                    backoff = min(backoff * 2.0, 60.0)
                    continue

                if resp.status_code in (502, 503, 504):
                    print(f"[RETRY #{attempt}] Błąd serwera {resp.status_code}. Oczekiwanie {backoff:.1f}s...")
                    time.sleep(backoff)
                    backoff = min(backoff * 2.0, 60.0)
                    continue

                self.rate_limiter.on_success()
                return resp
            except (requests.ConnectionError, requests.Timeout) as e:
                print(f"[RETRY #{attempt}] Błąd sieci: {e}. Oczekiwanie {backoff:.1f}s...")
                time.sleep(backoff)
                backoff = min(backoff * 2.0, 60.0)

        return None

    def save_device_params(self) -> None:
        path = os.path.join(DIR_BASE, "device_params.json")
        if os.path.exists(path) and os.path.getsize(path) > 1000:
            print(f"[PARAMS] Plik parametrów już istnieje: {path}")
            return

        resp = self.post_with_backoff(
            DEVICE_PARAMS_URL,
            payload={"language": "pl", "productId": "0_270A_1", "timeDimension": 1},
        )
        if resp is not None and resp.status_code == 200:
            with open(path, "w", encoding="utf-8") as f:
                f.write(resp.text)
            print(f"[PARAMS] Zapisano definicję parametrów: {path}")

    def download_device_reports_backwards(self, end_date: datetime.date) -> None:
        print(f"\n[URZĄDZENIE] Pobieranie szczegółów urządzenia wstecz od {end_date}...")
        curr_end = end_date
        consecutive_empty = 0

        while consecutive_empty < 2 and curr_end >= datetime.date(2020, 1, 1):
            curr_start = curr_end - datetime.timedelta(days=6)
            s_str = curr_start.strftime("%Y-%m-%d")
            e_str = curr_end.strftime("%Y-%m-%d")
            out_file = os.path.join(DIR_DEVICE, f"device_{s_str}_{e_str}.csv")

            if os.path.exists(out_file) and os.path.getsize(out_file) > 500:
                print(f"[URZĄDZENIE] Pomijanie (istnieje): {os.path.basename(out_file)}")
                consecutive_empty = 0
            else:
                payload = {
                    "deviceId": 221614516,
                    "deviceSn": "SS2ES106M6L912",
                    "displayParams": [
                        {"primaryId": 25688, "storageName": "TPG", "name": "Total Power Generation", "unit": "W", "dataType": 2, "enumDataMap": None},
                        {"primaryId": 12923, "storageName": "Et_ge0", "name": "Produkcja skumulowana (aktywna)", "unit": "kWh", "dataType": 2, "enumDataMap": None},
                        {"primaryId": 12972, "storageName": "Etdy_ge1", "name": "Dzienna produkcja (aktywna)", "unit": "kWh", "dataType": 2, "enumDataMap": None},
                        {"primaryId": 12899, "storageName": "AV1", "name": "Napięcie AC R/U/A", "unit": "V", "dataType": 2, "enumDataMap": None},
                        {"primaryId": 12901, "storageName": "AV2", "name": "Napięcie AC S/V/B", "unit": "V", "dataType": 2, "enumDataMap": None},
                        {"primaryId": 12903, "storageName": "AV3", "name": "Napięcie AC T/W/C", "unit": "V", "dataType": 2, "enumDataMap": None},
                    ],
                    "isPage": True,
                    "startDay": s_str,
                    "endDay": e_str,
                    "startMonth": None,
                    "endMonth": None,
                    "startYear": None,
                    "endYear": None,
                    "language": "pl",
                    "orderDirection": "DESC",
                    "orderProperty": "collectTime",
                    "parentSn": "1779145154",
                    "parentTypeName": "Logger",
                    "exportFormat": "csv",
                    "reportFields": [
                        {"name": "Nazwa urządzenia", "storageName": "TYPE_NAME", "unit": ""},
                        {"name": "SN", "storageName": "DEVICE_SN", "unit": ""},
                        {"name": "Zaktualizowany czas", "storageName": "COLLECTION_TIME", "unit": ""},
                    ],
                    "timeDimension": 1,
                    "timeZone": "Europe/Amsterdam",
                    "typeName": "Falownik",
                }

                resp = self.post_with_backoff(DEVICE_URL, payload)
                if resp is None:
                    consecutive_empty += 1
                else:
                    txt = resp.text
                    if "NO_DATA_FOR_NOW" in txt or len(txt.strip().splitlines()) <= 1:
                        print(f"[URZĄDZENIE] Brak danych dla {s_str} .. {e_str}. Zatrzymanie.")
                        break
                    else:
                        with open(out_file, "w", encoding="utf-8") as f:
                            f.write(txt)
                        lines = len(txt.strip().splitlines())
                        print(f"[URZĄDZENIE] Zapisano: {os.path.basename(out_file)} ({lines} linii, tempo: {self.rate_limiter.current_delay:.1f}s)")
                        consecutive_empty = 0

            curr_end = curr_start - datetime.timedelta(days=1)

        print("[URZĄDZENIE] Zakończono etap pobierania raportów urządzenia.")

    def download_station_reports_backwards(self, start_date: datetime.date) -> None:
        print(f"\n[STACJA] Pobieranie raportów stacji wstecz od {start_date}...")
        curr_year = start_date.year
        curr_month = start_date.month
        consecutive_empty = 0

        while consecutive_empty < 2 and curr_year >= 2018:
            m_start = datetime.date(curr_year, curr_month, 1)
            if curr_year == start_date.year and curr_month == start_date.month:
                m_end = start_date
            else:
                next_m = m_start.replace(day=28) + datetime.timedelta(days=4)
                m_end = next_m - datetime.timedelta(days=next_m.day)

            out_file = os.path.join(DIR_STATION, f"station_{curr_year}_{curr_month:02d}.xlsx")

            if os.path.exists(out_file) and os.path.getsize(out_file) > 1000:
                print(f"[STACJA] Pomijanie (istnieje): {os.path.basename(out_file)}")
                consecutive_empty = 0
            else:
                payload = {
                    "timeType": "1",
                    "startTime": m_start.strftime("%Y-%m-%d"),
                    "endTime": m_end.strftime("%Y-%m-%d"),
                    "reportFields": [
                        {"name": "Nazwa instalacji", "storageName": "NAME"},
                        {"name": "Zaktualizowany czas", "storageName": "COLLECTION_TIME"},
                        {"name": "Strefa czasowa", "storageName": "TIMEZONE"},
                        {"name": "Moc produkcyjna(W)", "storageName": "GENERATE_POWER"},
                    ],
                }

                resp = self.post_with_backoff(STATION_URL, payload)
                if resp is None:
                    consecutive_empty += 1
                else:
                    if resp.headers.get("Content-Type", "").startswith("application/json"):
                        txt = resp.text
                        if "NO_DATA" in txt or "error" in txt.lower() or len(resp.content) < 500:
                            print(f"[STACJA] Brak danych dla {curr_year}-{curr_month:02d}. Zatrzymanie.")
                            break
                        else:
                            break
                    elif len(resp.content) <= 3600:
                        print(f"[STACJA] Plik {curr_year}-{curr_month:02d} pusty (brak produkcji, instalacja jeszcze nie istniała). Zatrzymanie.")
                        break
                    else:
                        with open(out_file, "wb") as f:
                            f.write(resp.content)
                        size_kb = len(resp.content) / 1024.0
                        print(f"[STACJA] Zapisano: {os.path.basename(out_file)} ({size_kb:.1f} KB, tempo: {self.rate_limiter.current_delay:.1f}s)")
                        consecutive_empty = 0

            if curr_month == 1:
                curr_month = 12
                curr_year -= 1
            else:
                curr_month -= 1

        print("[STACJA] Zakończono etap pobierania raportów stacji.")


def main():
    default_token = (
        "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJ1c2VyX25hbWUiOiIwX3BpZXRyeWthMUBnbWFpbC5jb21fMiIsIm1vZGlmeV9wYXNzd29yZCI6MSwic2NvcGUiOlsiYWxsIl0s"
        "ImRldGFpbCI6eyJvcmdhbml6YXRpb25JZCI6MCwicm9sZUlkIjotMSwidXNlcklkIjoxNDA3NzkwLCJ2ZXJzaW9uIjoxMDAxLCJp"
        "ZGVudGlmaWVyIjoicGlldHJ5a2ExQGdtYWlsLmNvbSIsImlkZW50aXR5VHlwZSI6MiwibWRjIjoiRk9SRUlHTl8xIn0sImV4cCI6"
        "MTc5MzQwMTI0NywibWRjIjoiRk9SRUlHTl8xIiwiYXV0aG9yaXRpZXMiOlsiYWxsIl0sImp0aSI6IjA4OGY0ZGRjLTEzNzctNGM"
        "5Ny05ZjA2LTNmN2NiZjNhNzI3MSIsImNsaWVudF9pZCI6InRlc3QifQ."
        "RefiPW2OVyJkiuh3ko-Tw_um8ZUxPYOb7oh1Nb_fahfQ9vpJiYqKjxDBNBfnr3kp3y-_vSiN4-rEcXMK-MA4q4Jd1RGQKzyai2"
        "67YGQG21E8NxoaMUK5rUoNY9pIFBOXCb-JrKmsW38lPHZ_sgw7qw18MKIr7vlwGo2_Xp1O39v3RtGqDG00CdNUdIidfqjmvK_c"
        "uMS2n3jDjf3mPWH7GkInK4COgXziWQpKI4Ji-krxlHsbmpEiH7xocnVx0wwwi3wXYw_ZOWUWmOmm_JcOLNL9lN4AAomM21zcO0"
        "51AaGBoPROUyrSLu1M20HZt-KrMvg7obDMaQAokgsTw0CqIA"
    )

    default_cookie = (
        "acw_tc=0a09b1e117933147754582530e773a7f19ad7ba61b3e542e6937b436d8d2e3; "
        "igen_cookie_consent={\"timestamp\":\"2026-10-29T22:59:40.030Z\",\"categories\":{\"necessary\":true,\"analytics\":false,\"function\":false},\"version\":\"1.0\",\"language\":\"pl\"}; "
        "9ac11337b7141049af7c75b907e61cc5=" + default_token + "; "
        "442287045fabeaa868450dec4baee7f4=eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VyX25hbWUiOiIwX3BpZXRyeWthMUBnbWFpbC5jb21fMiIsIm1vZGlmeV9wYXNzd29yZCI6MSwic2NvcGUiOlsiYWxsIl0sImF0aSI6IjA4OGY0ZGRjLTEzNzctNGM5Ny05ZjA2LTNmN2NiZjNhNzI3MSIsImRldGFpbCI6eyJvcmdhbml6YXRpb25JZCI6MCwicm9sZUlkIjotMSwidXNlcklkIjoxNDA3NzkwLCJ2ZXJzaW9uIjoxMDAxLCJpZGVudGlmaWVyIjoicGlldHJ5a2ExQGdtYWlsLmNvbSIsImlkZW50aXR5VHlwZSI6MiwibWRjIjoiRk9SRUlHTl8xIn0sImV4cCI6MTgwODg2Njg0NywibWRjIjoiRk9SRUlHTl8xIiwiYXV0aG9yaXRpZXMiOlsiYWxsIl0sImp0aSI6ImE2MmNjMTFkLTcyYjgtNDFlNi1iYjY5LTMxNDU3MzVkZjE0MiIsImNsaWVudF9pZCI6InRlc3QifQ.Pady9aXpyWVMu-i5pA565QjK8ITvF33n0qNFN4W1USzrVaK72inSnyVoaav4Qsht3O9yB-mvkgCCKV4WX-e9a5PeHsthfzPEtSAB3S1dNuwb6GyFv-21ZM8tIr4z8ivsPy2B8h-9tC0qhJf7SWkRIQ2FtyoEu4TH2RAFqtn3nWvHynQOB7AuzZ0geeDtRMs8i2NkZJJXqVwjI6GY_LtSd-gGLgEJay3zu9_a0latERJlwFMIJBCpWgMPJjweaiOBJqlW_CCOXm9NIqODiMsSYBlF7r6b5nKuXqmrZiX4ZhKY_cRKHwlpJpeAuxNwhm1TVtWRKF7lLYAREkTDV-T-1g"
    )

    downloader = SolarmanDownloader(token=default_token, cookie=default_cookie)
    downloader.save_device_params()

    end_date = datetime.date(2026, 10, 29)
    downloader.download_device_reports_backwards(end_date=end_date)
    downloader.download_station_reports_backwards(start_date=end_date)


if __name__ == "__main__":
    main()
