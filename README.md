# Monitor i analizator bilansu energii fotowoltaicznej

Desktopowa aplikacja okienkowa w języku Python (PyQt6) do monitorowania, bilansowania i analizy przepływów energii w instalacji fotowoltaicznej (PV).

Projekt z przedmiotu **Analiza danych w językach R i Python** (Politechnika Rzeszowska). Pełny opis znajduje się w pliku [dokumentacja.pdf](dokumentacja.pdf) (źródło: [dokumentacja.typ](dokumentacja.typ)).

## Źródła danych

- **Licznik dwukierunkowy F&F FOX** — surowe eksporty CSV oraz bieżąca telemetria z serwera `https://api.tau2c.top/api/series?project=power` (ostatnie 48 godzin + odpytywanie przyrostowe parametrem `since`).
- **Falownik SolarmanPV** — raporty produkcji PV (pliki XLSX i CSV, Dane Instalacji i Dane urządzenia).
- **Polskie Sieci Elektroenergetyczne (PSE)** — publiczne API rynkowych cen energii elektrycznej (`https://api.raporty.pse.pl/api/rce-pln`) z lokalnym cache oraz zapisem do SQLite.

## Funkcjonalności

- **Wykresy i Trendy** — bilans przepływów energii (PV, zużycie, import, export), wykorzystanie energii PV (autokonsumpcja vs export) oraz przebieg rynkowej ceny energii PSE (`RCEm`, `RCE-d`, `RCE 15-min`). Legenda przesuwa się na przeciwną stronę wykresu po najechaniu kursorem.
- **Szybkie presety dat i agregacje** — przełączanie zakresów (`48h`, `7 dni`, `30 dni`, `Rok`, `Wszystko`) oraz agregacji (`Raw`, `Godzinowa`, `Dobowa`, `Miesięczna`).
- **Tabela pomiarów** — podgląd przefiltrowanych danych z wyszukiwarką na żywo i eksportem do CSV.
- **Monitor na żywo** — podgląd trzech faz (moc, napięcie, prąd, import, export) oraz wykres mocy całkowitej i napięć faz L1–L3 z ostatnich 48 godzin.
- **Praca offline i synchronizacja w tle** — aplikacja otwiera dane z lokalnej bazy `energy_data.db` i w tle dociąga nowe pomiary z `api.tau2c.top` oraz brakujące ceny PSE.

## Struktura projektu

| Plik | Rola |
|---|---|
| `main.py` | Punkt wejścia aplikacji GUI i rejestratora CLI |
| `gui.py` | Interfejs PyQt6, wykresy Matplotlib, wątki synchronizacji i monitora |
| `energy_engine.py` | Bilansowanie wektorowe energii, wskaźniki KPI, kalkulacja finansowa |
| `database.py` | Baza SQLite (`energy_data.db`) i zapis przyrostowy (`upsert`) |
| `tau2c_client.py` | Klient HTTP dla `api.tau2c.top` (agregacja 15-min/1-min i `since`) |
| `pse_client.py` | Klient publicznego API PSE z cache dziennym |
| `solarman_client.py` | Parser raportów XLSX/CSV z SolarmanPV |
| `ff_importer.py` | Strumieniowy parser surowych eksportów CSV licznika F&F FOX |
| `tests/test_project.py` | Zestaw 8 testów jednostkowych (`unittest`) |
| `default.nix` | Definicja środowiska zależności w Nix |

## Uruchomienie

### Środowisko Nix

```bash
nix-shell --run "python3 main.py"
```

### Standardowe środowisko Python

```bash
pip install PyQt6 pandas numpy matplotlib requests openpyxl
python3 main.py
```

### Testy jednostkowe

```bash
python3 -m unittest discover -s tests -v
```

### Kompilacja dokumentacji

```bash
typst compile dokumentacja.typ
```
