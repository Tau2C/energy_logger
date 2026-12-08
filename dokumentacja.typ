#import "tm-template.typ": *

#show: project.with(
  student: "Damian Pietryka",
  album: "177140",
  grupa: "4EF-DI AA / P3",
  data: "Rzeszów, 09.12.2026",
  przedmiot: "Analiza danych w językach R i Python",
  podtytul: "Dokumentacja projektu",
  naglowek_dok: "Dokumentacja projektu",
  cwiczenie: "Monitor i analizator bilansu energii fotowoltaicznej",
  logo-dir: "logo",
)

= Temat projektu

Celem projektu jest stworzenie desktopowej aplikacji okienkowej w języku Python (PyQt6) do monitorowania, bilansowania i analizy przepływów energii w prosumenckiej instalacji fotowoltaicznej (PV).

Aplikacja łączy rzeczywiste pomiary z trójfazowego licznika dwukierunkowego F&F FOX, dane produkcyjne falownika SolarmanPV oraz publiczne rynkowe ceny energii elektrycznej (RCE) publikowane przez Polskie Sieci Elektroenergetyczne (PSE) [1]. Narzędzie oblicza bilans energetyczny, wskaźniki autokonsumpcji i samowystarczalności oraz szacuje wynik finansowy według aktualnych stawek rynkowych.

= Dane

Projekt integruje trzy źródła szeregów czasowych sprowadzone do wspólnej siatki 15-minutowej:

- *Licznik dwukierunkowy F&F FOX* — skumulowana energia pobrana (import) i oddana (export), moc czynna oraz napięcia faz L1–L3. Historia od grudnia 2023 roku pochodzi z eksportów CSV licznika, a bieżące pomiary (ostatnie 48 godzin) aplikacja pobiera z publicznego serwera telemetrii MQTT -> HTTP JSON (`api.tau2c.top`) [2].
- *Falownik SolarmanPV* — raporty produkcji PV (pliki XLSX i CSV z portalu SolarmanPV) z mocą generacji i wyliczoną energią przyrostową.
- *Publiczne API PSE (`rce-pln`)* — oficjalne 15-minutowe rynkowe ceny energii elektrycznej (RCE) w zł/MWh oraz wyliczane na ich podstawie stawki dzienne (RCE-d) i miesięczne (RCEm) [1].

Na dzień 09.12.2026 baza danych SQLite (`energy_data.db`) zawiera ponad 496 tysięcy rekordów w czterech głównych tabelach analitycznych. Wszystkie tabele używają kolumny `timestamp` jako klucza głównego (`PRIMARY KEY`), co gwarantuje brak duplikatów przy wielokrotnym imporcie i synchronizacji (`INSERT OR REPLACE`).

#figure(
  table(
    columns: (1.5fr, 1fr, 1.5fr, 2.5fr),
    inset: 6pt,
    align: (left, right, center, left),
    stroke: 0.5pt + TMline,
    fill: (_, row) => if row == 0 { TMkiaLight } else { white },
    table.header(
      [*Tabela*], [*Rekordy*], [*Zakres dat*], [*Główne kolumny*]
    ),
    [`meter_readings`], [92 222], [2023-12-23 – 2026-12-08], [`timestamp`, `import_total_wh`, `export_total_wh`, `import_kwh`, `export_kwh`, `power_total_w`, `voltage_l1..l3_v`],
    [`pv_production`], [132 123], [2023-02-14 – 2026-12-08], [`timestamp`, `pv_power_w`, `pv_energy_kwh`],
    [`pse_prices`], [138 328], [2023-01-01 – 2026-12-09], [`timestamp`, `rce_price_pln_kwh`, `rce_price_pln_mwh`, `business_date`],
    [`energy_balance`], [133 759], [2023-02-14 – 2026-12-08], [`timestamp`, `pv_energy_kwh`, `import_kwh`, `export_kwh`, `consumption_kwh`, `autoconsumption_kwh`, `rce_price_pln_kwh`, `export_value_pln`, `import_cost_pln`],
  ),
  caption: [Struktura i stan tabel w bazie SQLite `energy_data.db` (stan na 09.12.2026)],
)

= Budowa projektu

Kod źródłowy podzielono na niezależne moduły odpowiedzialne za pobieranie danych, przetwarzanie, bazę danych oraz interfejs graficzny:

- `main.py` — punkt wejścia uruchamiający aplikację GUI (PyQt6) lub rejestrator konsolowy.
- `gui.py` — główne okno aplikacji desktopowej, wątki synchronizacji i monitora na żywo oraz wykresy Matplotlib.
- `energy_engine.py` — silnik analityczny: łączenie źródeł, bilansowanie wektorowe, agregacje czasowe, wskaźniki KPI i kalkulacja finansowa.
- `database.py` — warstwa SQLite (`DatabaseManager`) z operacjami przyrostowego zapisu (`upsert_meter_df`, `upsert_pv_df`, `upsert_pse_dict`).
- `tau2c_client.py` — klient HTTP dla serwera telemetrii `api.tau2c.top` obsługujący pełny bufor 48h oraz przyrostowe odpytywanie parametrem `since`.
- `pse_client.py` — klient publicznego API PSE z lokalnym cache JSON (`cache_pse/`) oraz automatycznym dociąganiem brakujących dni.
- `solarman_client.py` — parser raportów XLSX/CSV z falownika SolarmanPV z normalizacją nagłówków i filtracją anomalii.
- `ff_importer.py` — strumieniowy parser dużych surowych eksportów CSV licznika F&F FOX (ponad 700 tys. wierszy w ok. 3 s).
- `energy_logger.py` — klient lokalnego REST API licznika F&F (tryb awaryjny w sieci LAN).
- `tests/test_project.py` — zestaw 8 testów jednostkowych (`unittest`).
- `default.nix` — deklaratywna definicja powtarzalnego środowiska uruchomieniowego Nix.

== Pobieranie i integracja danych

Synchronizacja danych w tle (`DataSyncWorker` w `QThread`) przebiega bez blokowania interfejsu graficznego:

1. Klient `Tau2cApiClient` wysyła zapytanie `GET https://api.tau2c.top/api/series?project=power` i jednym żądaniem tworzy dwa zestawy danych: przedziały 15-minutowe do tabeli `meter_readings` oraz serię 1-minutową na wykres w zakładce `Monitor na żywo`.
2. Dla liczników skumulowanych (`Total_Energy_Import`, `Total_Energy_Export`) funkcja pobiera ostatnią próbkę w oknie 15-minutowym, uzupełnia puste okna (`.ffill().bfill()`) i wylicza przyrost kwadransowy w kWh. Dla mocy i napięć wylicza średnią arytmetyczną w oknie.
3. Klient `PseClient` sprawdza najnowszą datę w `pse_prices`, a brakujące dni pobiera z publicznego API `https://api.raporty.pse.pl/api/rce-pln`, zapisując cache JSON i rekordy w SQLite.
4. Przy ręcznym imporcie z menu `Plik` aplikacja automatycznie rozpoznaje zarówno surowe eksporty F&F FOX (`Device: ...`), jak i raporty SolarmanPV (Dane Instalacji oraz Dane urządzenia w formatach XLSX i CSV).

== Aplikacja desktopowa i analiza danych

Przy uruchomieniu aplikacja wczytuje natychmiast ostatnie 30 dni z lokalnej bazy `energy_data.db` (działa w pełni offline), a w tle uruchamia cichą synchronizację `api.tau2c.top` i brakujących cen PSE.

Główne okno składa się z paska filtrów (zakres dat, szybkie presety `48h`, `7 dni`, `30 dni`, `Rok`, `Wszystko`, agregacja `Raw` / `Godzinowa` / `Dobowa` / `Miesięczna`, tryb rozliczenia PSE i cena zakupu), paska 8 kart wskaźników KPI oraz trzech zakładek:

- *Wykresy i Trendy* — trzy zsynchronizowane wykresy Matplotlib: bilans przepływów energii (produkcja PV, zużycie, import, export), wykorzystanie energii PV (autokonsumpcja vs export) oraz przebieg rynkowej ceny energii PSE. Legenda przesuwa się dynamicznie na przeciwną stronę wykresu po najechaniu kursorem.
- *Tabela pomiarów* — interaktywny podgląd przefiltrowanych i zagregowanych rekordów z wyszukiwarką tekstową na żywo oraz eksportem do pliku CSV.
- *Monitor na żywo* — podgląd parametrów trzech faz (moc, napięcie, prąd, import, export) oraz wykres mocy całkowitej i napięć faz L1–L3 z ostatnich 48 godzin (z zaznaczonym limitem 253 V). Monitor odpytuje serwer przyrostowo parametrem `since=<next_since>`.

Bilansowanie energii w `energy_engine.py` realizuje metodę wektorową (zgodnie z art. 4 ustawy o OZE): w każdym oknie czasowym rozliczany jest bilans netto wymiany z siecią. Zużycie całkowite domu wyznaczane jest jako suma produkcji PV i bilansu sieci, a autokonsumpcja jako różnica produkcji PV i eksportu netto.

= Uruchomienie

== W środowisku Nix (zalecane)

```bash
nix-shell --run "python3 main.py"
```

Uruchomienie testów jednostkowych:

```bash
nix-shell --run "python3 -m unittest discover -s tests -v"
```

== W standardowym środowisku Python

```bash
pip install PyQt6 pandas numpy matplotlib requests openpyxl
python3 main.py
```

= Technologie

#figure(
  table(
    columns: (1.5fr, 3.5fr),
    inset: 6pt,
    align: (left, left),
    stroke: 0.5pt + TMline,
    fill: (_, row) => if row == 0 { TMkiaLight } else { white },
    table.header(
      [*Technologia*], [*Zastosowanie w projekcie*]
    ),
    [Python 3.14], [główny język implementacji projektu],
    [PyQt6], [natywny interfejs desktopowy (GUI), wątki `QThread`, menu i tabele],
    [pandas / NumPy], [przetwarzanie szeregów czasowych, resampling 15-min i bilansowanie],
    [Matplotlib], [wykresy osadzone w GUI (`FigureCanvasQTAgg`) z dynamiczną legendą],
    [SQLite], [lokalna relacyjna baza danych (`energy_data.db`) z zapisem przyrostowym],
    [requests], [komunikacja HTTP z API PSE, serwerem `api.tau2c.top` i licznikiem F&F],
    [openpyxl], [odczyt raportów produkcyjnych Excel (.xlsx) z falownika SolarmanPV],
    [Nix (`default.nix`)], [odtwarzalne środowisko zależności projektu],
  ),
  caption: [Technologie wykorzystane w projekcie],
)

= Testy i weryfikacja

Poprawność przetwarzania danych weryfikuje zestaw 8 testów jednostkowych w `tests/test_project.py`:

- parsowanie plików Excel i CSV z falownika SolarmanPV (w tym normalizacja twardych spacji `\xa0` w nagłówkach),
- integracja szeregów licznika F&F oraz produkcji PV na wspólnej siatce 15-minutowej,
- obliczenia wskaźników KPI oraz eksport przefiltrowanego widoku do pliku CSV,
- parsowanie odpowiedzi JSON z `api.tau2c.top`, tryb przyrostowy `since` (zachowanie stanu przy `reset=False`),
- operacje zapisu przyrostowego (`upsert_meter_df`, `upsert_pv_df`, `upsert_pse_dict`) w bazie SQLite.

= Kod źródłowy

Kod źródłowy projektu oraz plik konfiguracyjny środowiska Nix są dostępne w repozytorium GitHub: #link("https://github.com/Tau2C/energy_logger")[https://github.com/Tau2C/energy_logger].

= Literatura

+ API Polskich Sieci Elektroenergetycznych (Rynkowa Cena Energii Elektrycznej — `rce-pln`), #link("https://api.raporty.pse.pl/")[https://api.raporty.pse.pl/]. Dostęp: 09.12.2026.
+ Serwer telemetrii licznika energii (MQTT -> HTTP JSON), #link("https://api.tau2c.top/api/series?project=power")[https://api.tau2c.top/api/series?project=power]. Dostęp: 09.12.2026.
+ Dokumentacja biblioteki PyQt6 oraz Matplotlib Qt Backend (`FigureCanvasQTAgg`), #link("https://matplotlib.org/")[https://matplotlib.org/]. Dostęp: 09.12.2026.
