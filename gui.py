"""Graficzny interfejs użytkownika (PyQt6) dla monitora i analizatora bilansu energii.

Zawiera 3 główne zakładki:
1. Wykresy i Trendy (Matplotlib) z szybkimi presetami zakresu dat,
2. Tabela pomiarów z wyszukiwarką i eksportem CSV,
3. Monitor na żywo (api.tau2c.top / LAN) z wykresem mocy i napięć z ostatnich 48h.
"""

from __future__ import annotations

import datetime
import os
import sys
from typing import Dict, Optional

import pandas as pd
from PyQt6.QtCore import QDate, QThread, pyqtSignal, Qt
from PyQt6.QtGui import QAction, QFont
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure

from energy_engine import EnergyEngine
from energy_logger import EnergyMeterClient, append_reading_to_csv
from pse_client import PseClient
from tau2c_client import DEFAULT_TAU2C_BASE_URL, DEFAULT_TAU2C_PROJECT, Tau2cApiClient


class DataSyncWorker(QThread):
    """Wątek tła do synchronizacji pomiarów z api.tau2c.top oraz brakujących cen PSE."""

    sync_finished = pyqtSignal(dict)
    sync_failed = pyqtSignal(str, bool)

    def __init__(
        self,
        base_url: str = DEFAULT_TAU2C_BASE_URL,
        project: str = DEFAULT_TAU2C_PROJECT,
        pse_start_date: Optional[datetime.date] = None,
        silent: bool = False,
    ):
        super().__init__()
        self.base_url = base_url
        self.project = project
        self.pse_start_date = pse_start_date
        self.silent = silent

    def run(self) -> None:
        result: Dict[str, object] = {
            "df_meter": pd.DataFrame(),
            "df_live": pd.DataFrame(),
            "next_since": 0,
            "pse_new": {},
            "errors": [],
            "silent": self.silent,
        }

        # 1. Pobierz dane z api.tau2c.top (15-min do bazy + 1-min na wykres 48h)
        try:
            client = Tau2cApiClient(base_url=self.base_url, project=self.project)
            df_meter, df_live, next_since = client.fetch_meter_and_live_dfs(meter_rule="15min", live_rule="1min")
            result["df_meter"] = df_meter
            result["df_live"] = df_live
            result["next_since"] = int(next_since or 0)
        except Exception as e:
            result["errors"].append(f"API tau2c.top: {e}")

        # 2. Dociągnij brakujące dni cen RCE z publicznego API PSE
        try:
            pse = PseClient()
            today = datetime.date.today()
            start_d = self.pse_start_date or (today - datetime.timedelta(days=45))
            if start_d <= today:
                pse_new = pse.fetch_missing_days(start_d, today, max_online_fetch_days=60, allow_network=True)
                result["pse_new"] = pse_new
        except Exception as e:
            result["errors"].append(f"API PSE: {e}")

        if result["df_meter"].empty and not result["pse_new"] and result["errors"]:
            self.sync_failed.emit("\n".join(result["errors"]), self.silent)
            return

        self.sync_finished.emit(result)


class LiveLoggerWorker(QThread):
    """Wątek tła do ciągłego odpytywania licznika energii (API tau2c.top z since lub lokalny F&F)."""

    new_reading = pyqtSignal(dict)
    log_message = pyqtSignal(str)

    def __init__(
        self,
        base_url: str = DEFAULT_TAU2C_BASE_URL,
        interval: float = 10.0,
        csv_file: str = "energy_log.csv",
        source_mode: str = "api",
        project: str = DEFAULT_TAU2C_PROJECT,
    ):
        super().__init__()
        self.base_url = base_url
        self.interval = interval
        self.csv_file = csv_file
        self.source_mode = source_mode
        self.project = project
        self.is_running = True
        if source_mode == "api":
            self.api_client: Optional[Tau2cApiClient] = Tau2cApiClient(base_url=self.base_url, project=self.project)
            self.local_client: Optional[EnergyMeterClient] = None
        else:
            self.api_client = None
            self.local_client = EnergyMeterClient(base_url=self.base_url)

    def run(self) -> None:
        if self.source_mode == "api":
            self.log_message.emit(
                f"Uruchomiono monitor API: {self.base_url}/api/series?project={self.project} (interwał: {self.interval}s)"
            )
        else:
            self.log_message.emit(f"Uruchomiono monitor LAN: {self.base_url} (interwał: {self.interval}s)")

        while self.is_running:
            try:
                if self.api_client is not None:
                    reading = self.api_client.fetch_latest_reading(incremental=True)
                elif self.local_client is not None:
                    reading = self.local_client.fetch_combined_reading()
                else:
                    reading = None

                if reading is not None:
                    append_reading_to_csv(self.csv_file, reading)
                    self.new_reading.emit(reading)
            except Exception as e:
                self.log_message.emit(f"Błąd odczytu: {e}")

            steps = int(self.interval * 10)
            for _ in range(steps):
                if not self.is_running:
                    break
                self.msleep(100)
        self.log_message.emit("Monitor zatrzymany.")

    def stop(self) -> None:
        self.is_running = False


class MetricCard(QGroupBox):
    """Karta KPI prezentująca pojedynczą metrykę."""

    def __init__(self, title: str, unit: str, color_hex: str = "#2b6cb0"):
        super().__init__()
        self.setStyleSheet(
            f"""
            QGroupBox {{
                border: 1px solid #cbd5e0;
                border-radius: 6px;
                background-color: #ffffff;
                padding: 8px;
            }}
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(2)

        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet("color: #4a5568; font-size: 11px; font-weight: bold;")
        self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_value = QLabel("0.0")
        val_font = QFont("Sans", 15, QFont.Weight.Bold)
        self.lbl_value.setFont(val_font)
        self.lbl_value.setStyleSheet(f"color: {color_hex};")
        self.lbl_value.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_unit = QLabel(unit)
        self.lbl_unit.setStyleSheet("color: #718096; font-size: 10px;")
        self.lbl_unit.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout.addWidget(self.lbl_title)
        layout.addWidget(self.lbl_value)
        layout.addWidget(self.lbl_unit)

    def set_value(self, val: str) -> None:
        self.lbl_value.setText(val)


class MainWindow(QMainWindow):
    """Główne okno aplikacji Monitor i analizator energii."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Monitor i analizator energii fotowoltaicznej | F&F & Solarman & PSE")
        self.resize(1240, 820)

        self.engine = EnergyEngine()
        self.logger_worker: Optional[LiveLoggerWorker] = None
        self.sync_worker: Optional[DataSyncWorker] = None
        self.live_history_df: pd.DataFrame = pd.DataFrame()
        self.active_preset_days: Optional[int] = 30

        self._setup_menu()
        self._setup_ui()
        self._load_initial_data()
        # Cicha synchronizacja w tle (api.tau2c.top + brakujące ceny PSE)
        self._start_sync(silent=True)

    def _setup_menu(self) -> None:
        menubar = self.menuBar()
        file_menu = menubar.addMenu("Plik")

        act_open_db = QAction("Otwórz bazę SQLite (.db)...", self)
        act_open_db.triggered.connect(self._on_load_db_file)
        file_menu.addAction(act_open_db)

        act_import_pv = QAction("Importuj dane PV (Solarman Excel/CSV)...", self)
        act_import_pv.triggered.connect(self._on_load_pv_file)
        file_menu.addAction(act_import_pv)

        act_import_meter = QAction("Importuj dane licznika (F&F CSV)...", self)
        act_import_meter.triggered.connect(self._on_load_meter_file)
        file_menu.addAction(act_import_meter)

        file_menu.addSeparator()

        act_export = QAction("Eksportuj bieżący widok do CSV...", self)
        act_export.triggered.connect(self._on_export_csv)
        file_menu.addAction(act_export)

        file_menu.addSeparator()

        act_exit = QAction("Zakończ", self)
        act_exit.triggered.connect(self.close)
        file_menu.addAction(act_exit)

    def _setup_ui(self) -> None:
        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(12, 8, 12, 10)
        main_layout.setSpacing(8)

        # 1. Pasek filtrów i synchronizacji (2 zwięzłe wiersze)
        toolbar_box = QGroupBox("Filtry i synchronizacja danych")
        toolbar_vbox = QVBoxLayout(toolbar_box)
        toolbar_vbox.setContentsMargins(10, 6, 10, 6)
        toolbar_vbox.setSpacing(6)

        row_filters = QHBoxLayout()
        row_filters.setSpacing(8)

        self.date_start = QDateEdit()
        self.date_start.setCalendarPopup(True)
        self.date_start.setDisplayFormat("yyyy-MM-dd")

        self.date_end = QDateEdit()
        self.date_end.setCalendarPopup(True)
        self.date_end.setDisplayFormat("yyyy-MM-dd")

        self.combo_agg = QComboBox()
        self.combo_agg.addItems(["Brak (Raw)", "Godzinowa", "Dobowa", "Miesięczna"])
        self.combo_agg.setCurrentText("Dobowa")
        self.combo_agg.currentTextChanged.connect(self._on_filter_changed)

        self.combo_tariff_mode = QComboBox()
        self.combo_tariff_mode.addItems(["Miesięczna (RCEm)", "Dzienna (RCE-d)", "Dynamiczna (RCE 15-min)"])
        self.combo_tariff_mode.setCurrentText("Miesięczna (RCEm)")
        self.combo_tariff_mode.currentTextChanged.connect(self._on_tariff_mode_changed)

        self.spin_tariff = QDoubleSpinBox()
        self.spin_tariff.setRange(0.05, 5.0)
        self.spin_tariff.setDecimals(3)
        self.spin_tariff.setSingleStep(0.005)
        self.spin_tariff.setValue(0.505)
        self.spin_tariff.setPrefix("Zakup: ")
        self.spin_tariff.setSuffix(" zł/kWh")

        self.btn_apply = QPushButton("Zastosuj")
        self.btn_apply.setStyleSheet("background-color: #2b6cb0; color: white; font-weight: bold; padding: 4px 10px;")
        self.btn_apply.clicked.connect(self._on_manual_filter_apply)

        self.btn_sync_api = QPushButton("Synchronizuj API + PSE")
        self.btn_sync_api.setStyleSheet("background-color: #319795; color: white; font-weight: bold; padding: 4px 10px;")
        self.btn_sync_api.clicked.connect(lambda: self._start_sync(silent=False))

        self.btn_export = QPushButton("Eksportuj CSV")
        self.btn_export.setStyleSheet("background-color: #2f855a; color: white; font-weight: bold; padding: 4px 10px;")
        self.btn_export.clicked.connect(self._on_export_csv)

        row_filters.addWidget(QLabel("Od:"))
        row_filters.addWidget(self.date_start)
        row_filters.addWidget(QLabel("Do:"))
        row_filters.addWidget(self.date_end)
        row_filters.addWidget(QLabel("Agregacja:"))
        row_filters.addWidget(self.combo_agg)
        row_filters.addWidget(QLabel("Cena PSE:"))
        row_filters.addWidget(self.combo_tariff_mode)
        row_filters.addWidget(self.spin_tariff)
        row_filters.addWidget(self.btn_apply)
        row_filters.addStretch()
        row_filters.addWidget(self.btn_sync_api)
        row_filters.addWidget(self.btn_export)
        toolbar_vbox.addLayout(row_filters)

        # Wiersz szybkich presetów dat
        row_presets = QHBoxLayout()
        row_presets.setSpacing(6)
        row_presets.addWidget(QLabel("Szybki zakres:"))

        presets = [
            ("48h", 2, "Godzinowa"),
            ("7 dni", 7, "Dobowa"),
            ("30 dni", 30, "Dobowa"),
            ("Rok", 365, "Miesięczna"),
            ("Wszystko", None, "Miesięczna"),
        ]
        for label, days, default_agg in presets:
            btn = QPushButton(label)
            btn.setStyleSheet("padding: 2px 10px;")
            btn.clicked.connect(lambda _checked=False, d=days, a=default_agg: self._apply_date_preset(d, a))
            row_presets.addWidget(btn)

        row_presets.addStretch()
        self.lbl_data_status = QLabel("Stan danych: Oczekiwanie na załadowanie...")
        self.lbl_data_status.setStyleSheet("color: #2b6cb0; font-size: 11px; font-weight: bold;")
        row_presets.addWidget(self.lbl_data_status)
        toolbar_vbox.addLayout(row_presets)

        main_layout.addWidget(toolbar_box)

        # 2. Pasek kart wskaźników KPI
        kpi_layout = QHBoxLayout()
        kpi_layout.setSpacing(8)

        self.card_pv = MetricCard("Produkcja PV", "kWh", "#2f855a")
        self.card_import = MetricCard("Pobór z sieci", "kWh", "#c53030")
        self.card_export = MetricCard("Oddanie do sieci", "kWh", "#2b6cb0")
        self.card_con = MetricCard("Zużycie całkowite", "kWh", "#744210")
        self.card_auto = MetricCard("Autokonsumpcja", "%", "#6b46c1")
        self.card_self = MetricCard("Samowystarczalność", "%", "#319795")
        self.card_net = MetricCard("Bilans sieci (Net)", "kWh", "#2d3748")
        self.card_fin = MetricCard("Bilans finansowy", "PLN (PSE vs Zakup)", "#b7791f")

        for card in [
            self.card_pv,
            self.card_import,
            self.card_export,
            self.card_con,
            self.card_auto,
            self.card_self,
            self.card_net,
            self.card_fin,
        ]:
            kpi_layout.addWidget(card)

        main_layout.addLayout(kpi_layout)

        # 3. Zakładki główne (3 spójne widoki)
        self.tabs = QTabWidget()
        main_layout.addWidget(self.tabs, stretch=1)

        # Tab 1: Wykresy Matplotlib
        tab_charts = QWidget()
        layout_charts = QVBoxLayout(tab_charts)
        self.figure = Figure(figsize=(10, 6), dpi=100)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.mpl_connect("draw_event", lambda ev: self._cache_legend_bboxes(self.figure, ev))
        self.canvas.mpl_connect("motion_notify_event", lambda ev: self._on_chart_hover(self.canvas, ev))
        self.toolbar = NavigationToolbar2QT(self.canvas, tab_charts)
        layout_charts.addWidget(self.toolbar)
        layout_charts.addWidget(self.canvas)
        self.tabs.addTab(tab_charts, "Wykresy i Trendy")

        # Tab 2: Tabela danych
        tab_table = QWidget()
        layout_table = QVBoxLayout(tab_table)
        filter_bar = QHBoxLayout()
        self.txt_search = QLineEdit()
        self.txt_search.setPlaceholderText("Szukaj w tabeli...")
        self.txt_search.textChanged.connect(self._on_search_table)
        filter_bar.addWidget(QLabel("Wyszukiwarka:"))
        filter_bar.addWidget(self.txt_search)
        layout_table.addLayout(filter_bar)

        self.table = QTableWidget()
        self.table.setAlternatingRowColors(True)
        layout_table.addWidget(self.table)
        self.tabs.addTab(tab_table, "Tabela pomiarów")

        # Tab 3: Monitor na żywo (api.tau2c.top + wykres 48h)
        tab_live = QWidget()
        self._setup_live_tab(tab_live)
        self.tabs.addTab(tab_live, "Monitor na żywo")

    def _setup_live_tab(self, tab: QWidget) -> None:
        layout = QVBoxLayout(tab)
        layout.setSpacing(8)

        ctrl_box = QGroupBox("Sterowanie monitorem licznika (API tau2c.top / LAN)")
        ctrl_layout = QHBoxLayout(ctrl_box)

        self.combo_live_source = QComboBox()
        self.combo_live_source.addItems(["API tau2c.top (MQTT)", "Lokalny licznik F&F (LAN)"])
        self.combo_live_source.currentTextChanged.connect(self._on_live_source_changed)

        self.txt_host = QLineEdit(DEFAULT_TAU2C_BASE_URL)
        self.txt_project = QLineEdit(DEFAULT_TAU2C_PROJECT)
        self.txt_project.setMaximumWidth(110)

        self.spin_interval = QDoubleSpinBox()
        self.spin_interval.setRange(1.0, 60.0)
        self.spin_interval.setValue(10.0)
        self.spin_interval.setSuffix(" s")

        self.btn_live_toggle = QPushButton("Rozpocznij monitorowanie")
        self.btn_live_toggle.setStyleSheet("background-color: #2b6cb0; color: white; font-weight: bold; padding: 6px 12px;")
        self.btn_live_toggle.clicked.connect(self._toggle_live_logger)

        ctrl_layout.addWidget(QLabel("Źródło:"))
        ctrl_layout.addWidget(self.combo_live_source)
        ctrl_layout.addWidget(QLabel("Adres:"))
        ctrl_layout.addWidget(self.txt_host)
        ctrl_layout.addWidget(QLabel("Projekt:"))
        ctrl_layout.addWidget(self.txt_project)
        ctrl_layout.addWidget(QLabel("Interwał:"))
        ctrl_layout.addWidget(self.spin_interval)
        ctrl_layout.addWidget(self.btn_live_toggle)
        layout.addWidget(ctrl_box)

        # Podgląd faz (karty KPI)
        live_cards = QHBoxLayout()
        self.live_power = MetricCard("Moc całkowita czynna", "W", "#2b6cb0")
        self.live_l1 = MetricCard("Faza L1 (P / U / I)", "W / V / A", "#2d3748")
        self.live_l2 = MetricCard("Faza L2 (P / U / I)", "W / V / A", "#2d3748")
        self.live_l3 = MetricCard("Faza L3 (P / U / I)", "W / V / A", "#2d3748")
        self.live_imp = MetricCard("Skumulowany import", "kWh", "#c53030")
        self.live_exp = MetricCard("Skumulowany export", "kWh", "#2f855a")

        for card in [self.live_power, self.live_l1, self.live_l2, self.live_l3, self.live_imp, self.live_exp]:
            live_cards.addWidget(card)
        layout.addLayout(live_cards)

        # Splitter: u góry wykres mocy i napięć z ostatnich 48h, na dole tabela odczytów
        splitter = QSplitter(Qt.Orientation.Vertical)

        live_chart_container = QWidget()
        live_chart_layout = QVBoxLayout(live_chart_container)
        live_chart_layout.setContentsMargins(0, 0, 0, 0)
        self.live_figure = Figure(figsize=(10, 3.6), dpi=100)
        self.live_canvas = FigureCanvasQTAgg(self.live_figure)
        self.live_canvas.mpl_connect("draw_event", lambda ev: self._cache_legend_bboxes(self.live_figure, ev))
        self.live_canvas.mpl_connect("motion_notify_event", lambda ev: self._on_chart_hover(self.live_canvas, ev))
        live_chart_layout.addWidget(self.live_canvas)
        splitter.addWidget(live_chart_container)

        live_table_container = QWidget()
        live_table_layout = QVBoxLayout(live_table_container)
        live_table_layout.setContentsMargins(0, 0, 0, 0)
        self.live_table = QTableWidget()
        self.live_table.setColumnCount(8)
        self.live_table.setHorizontalHeaderLabels([
            "Czas", "Moc (W)", "L1 (W)", "L2 (W)", "L3 (W)", "Import (kWh)", "Export (kWh)", "Napięcia (V)"
        ])
        self.live_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        live_table_layout.addWidget(QLabel("Ostatnie odczyty na żywo:"))
        live_table_layout.addWidget(self.live_table)
        splitter.addWidget(live_table_container)

        splitter.setSizes([380, 200])
        layout.addWidget(splitter, stretch=1)

    def _load_initial_data(self) -> None:
        """Ładuje dane początkowe z bazy SQLite (natychmiast, również offline)."""
        db_file = "energy_data.db"
        if os.path.exists(db_file):
            try:
                self.engine.load_from_database(db_file, default_import_tariff_pln=self.spin_tariff.value())
                self._apply_date_preset(30, "Dobowa")
                return
            except Exception as e:
                print(f"Błąd ładowania z bazy SQLite: {e}")

        meter_file = "FF/ff_cleaned_15min.csv" if os.path.exists("FF/ff_cleaned_15min.csv") else None
        pv_file = None
        if os.path.exists("data_solarman/pv_cleaned_15min.csv"):
            pv_file = "data_solarman/pv_cleaned_15min.csv"
        elif os.path.exists("solarman_2024_06.xlsx"):
            pv_file = "solarman_2024_06.xlsx"

        if meter_file or pv_file:
            try:
                self.engine.load_data(meter_csv_path=meter_file, pv_file_path=pv_file, default_import_tariff_pln=self.spin_tariff.value())
                self._apply_date_preset(30, "Dobowa")
            except Exception as e:
                print(f"Błąd ładowania danych startowych: {e}")

    def _apply_date_preset(self, days: Optional[int], default_agg: Optional[str] = None) -> None:
        """Ustawia zakres dat względem najnowszego pomiaru i odświeża widoki."""
        self.active_preset_days = days
        if self.engine.df_raw.empty:
            return

        min_d = self.engine.df_raw["timestamp"].min().date()
        max_d = self.engine.df_raw["timestamp"].max().date()

        if days is None:
            start_d = min_d
        else:
            start_d = max(min_d, max_d - datetime.timedelta(days=days))

        self.date_start.setDate(QDate(start_d.year, start_d.month, start_d.day))
        self.date_end.setDate(QDate(max_d.year, max_d.month, max_d.day))

        if default_agg and self.combo_agg.currentText() != default_agg:
            self.combo_agg.blockSignals(True)
            self.combo_agg.setCurrentText(default_agg)
            self.combo_agg.blockSignals(False)

        self._on_filter_changed()

    def _on_manual_filter_apply(self) -> None:
        self.active_preset_days = None
        self._on_filter_changed()

    def _on_load_db_file(self) -> None:
        fn, _ = QFileDialog.getOpenFileName(self, "Wybierz bazę danych SQLite", "", "Baza SQLite (*.db *.sqlite *.sqlite3);;Wszystkie (*)")
        if fn:
            try:
                self.engine.load_from_database(fn, default_import_tariff_pln=self.spin_tariff.value())
                self._apply_date_preset(30, "Dobowa")
                QMessageBox.information(self, "Sukces", f"Załadowano dane z bazy SQLite: {os.path.basename(fn)}")
            except Exception as e:
                QMessageBox.critical(self, "Błąd", f"Nie udało się załadować bazy: {e}")

    def _on_load_pv_file(self) -> None:
        fn, _ = QFileDialog.getOpenFileName(self, "Wybierz plik PV (Solarman Excel / CSV)", "", "Pliki PV (*.xlsx *.xls *.csv);;Wszystkie (*)")
        if fn:
            try:
                rows = self.engine.load_pv_data(fn, merge_existing=True, save_to_db=True)
                self.engine.rebuild_combined_dataset(default_import_tariff_pln=self.spin_tariff.value())
                self._apply_date_preset(self.active_preset_days, None)
                m_info = f" | Połączono z licznikiem: {self.engine.meter_source_name}" if self.engine.meter_source_name else ""
                QMessageBox.information(
                    self,
                    "Sukces",
                    f"Załadowano i zapisano do bazy {rows:,} wierszy PV z: {os.path.basename(fn)}{m_info}",
                )
            except Exception as e:
                QMessageBox.critical(self, "Błąd", f"Nie udało się załadować pliku PV: {e}")

    def _on_load_meter_file(self) -> None:
        fn, _ = QFileDialog.getOpenFileName(self, "Wybierz plik licznika CSV", "", "Pliki CSV (*.csv);;Wszystkie (*)")
        if fn:
            try:
                rows = self.engine.load_meter_data(fn, merge_existing=True, save_to_db=True)
                self.engine.rebuild_combined_dataset(default_import_tariff_pln=self.spin_tariff.value())
                self._apply_date_preset(self.active_preset_days, None)
                pv_info = f" | Połączono z PV: {self.engine.pv_source_name}" if self.engine.pv_source_name else ""
                QMessageBox.information(
                    self,
                    "Sukces",
                    f"Załadowano i zapisano do bazy {rows:,} przedziałów z: {os.path.basename(fn)}{pv_info}",
                )
            except Exception as e:
                QMessageBox.critical(self, "Błąd", f"Nie udało się załadować pliku licznika: {e}")

    def _get_next_pse_sync_date(self) -> datetime.date:
        """Wyznacza najwcześniejszy dzień do dociągnięcia z API PSE."""
        today = datetime.date.today()
        try:
            stats = self.engine.db_manager.get_summary_stats()
            max_pse = stats.get("pse_prices", {}).get("max")
            if max_pse:
                d = datetime.date.fromisoformat(str(max_pse)[:10])
                return min(today, d + datetime.timedelta(days=1))
        except Exception:
            pass
        return today - datetime.timedelta(days=45)

    def _start_sync(self, silent: bool = False) -> None:
        if self.sync_worker and self.sync_worker.isRunning():
            return
        base_url = DEFAULT_TAU2C_BASE_URL
        project = self.txt_project.text().strip() or DEFAULT_TAU2C_PROJECT
        pse_start = self._get_next_pse_sync_date()

        self.btn_sync_api.setEnabled(False)
        self.btn_sync_api.setText("Synchronizacja...")
        self.lbl_data_status.setText("Synchronizacja w tle: api.tau2c.top + PSE...")

        self.sync_worker = DataSyncWorker(
            base_url=base_url,
            project=project,
            pse_start_date=pse_start,
            silent=silent,
        )
        self.sync_worker.sync_finished.connect(self._on_sync_finished)
        self.sync_worker.sync_failed.connect(self._on_sync_failed)
        self.sync_worker.start()

    def _on_sync_finished(self, result: dict) -> None:
        self.btn_sync_api.setEnabled(True)
        self.btn_sync_api.setText("Synchronizuj API + PSE")

        df_api: pd.DataFrame = result.get("df_meter", pd.DataFrame())
        df_live: pd.DataFrame = result.get("df_live", pd.DataFrame())
        pse_new: dict = result.get("pse_new", {})
        next_since: int = int(result.get("next_since", 0))
        errors: list = result.get("errors", [])
        silent: bool = bool(result.get("silent", False))
        project = self.txt_project.text().strip() or DEFAULT_TAU2C_PROJECT

        try:
            updated_db = False

            if pse_new:
                self.engine.db_manager.upsert_pse_dict(pse_new)
                updated_db = True

            if not df_api.empty:
                self.engine.db_manager.upsert_meter_df(df_api)
                if not self.engine.df_meter_loaded.empty:
                    combined = pd.concat([self.engine.df_meter_loaded, df_api], ignore_index=True)
                    combined["timestamp"] = pd.to_datetime(combined["timestamp"])
                    combined = combined.sort_values("timestamp").drop_duplicates(subset=["timestamp"], keep="last").reset_index(drop=True)
                    self.engine.df_meter_loaded = combined
                    api_tag = f"API:{project}"
                    if api_tag not in self.engine.meter_source_name:
                        self.engine.meter_source_name = (
                            f"{self.engine.meter_source_name} + {api_tag}" if self.engine.meter_source_name else api_tag
                        )
                else:
                    self.engine.df_meter_loaded = df_api
                    self.engine.meter_source_name = f"API:{project}"
                updated_db = True

            if not df_live.empty:
                self.live_history_df = df_live.copy()
                self._update_live_chart()
                self._populate_live_cards_from_df(df_live)

            if updated_db:
                self.engine.rebuild_combined_dataset(
                    default_import_tariff_pln=self.spin_tariff.value(),
                    settlement_mode=self.combo_tariff_mode.currentText(),
                )
                self.engine.db_manager.save_balance_df(self.engine.df_raw)
                self._apply_date_preset(self.active_preset_days, None)

            if not silent:
                msg_lines = []
                if not df_api.empty:
                    t_min = df_api["timestamp"].min().strftime("%Y-%m-%d %H:%M")
                    t_max = df_api["timestamp"].max().strftime("%Y-%m-%d %H:%M")
                    msg_lines.append(f"API tau2c.top: {len(df_api)} przedziałów 15-min ({t_min} – {t_max}, next_since={next_since})")
                if pse_new:
                    msg_lines.append(f"API PSE: dopisano {len(pse_new)} stawek RCE do bazy SQLite.")
                if errors:
                    msg_lines.append("Ostrzeżenia:\n" + "\n".join(errors))
                QMessageBox.information(self, "Synchronizacja zakończona", "\n".join(msg_lines) or "Dane są aktualne.")
        except Exception as e:
            if not silent:
                QMessageBox.critical(self, "Błąd zapisu", f"Wystąpił błąd przetwarzania: {e}")
            else:
                self.lbl_data_status.setText(f"Tryb offline (dane SQLite) | Błąd synchronizacji: {e}")

    def _on_sync_failed(self, err_msg: str, silent: bool) -> None:
        self.btn_sync_api.setEnabled(True)
        self.btn_sync_api.setText("Synchronizuj API + PSE")
        if silent:
            self._update_all_views()
            self.lbl_data_status.setText(self.lbl_data_status.text() + " | Tryb offline")
        else:
            self._update_all_views()
            QMessageBox.critical(self, "Błąd synchronizacji", f"Nie udało się pobrać danych:\n{err_msg}")

    def _on_filter_changed(self) -> None:
        if self.engine.df_raw.empty:
            return
        s_qdate = self.date_start.date()
        e_qdate = self.date_end.date()
        s_date = datetime.date(s_qdate.year(), s_qdate.month(), s_qdate.day())
        e_date = datetime.date(e_qdate.year(), e_qdate.month(), e_qdate.day())
        agg = self.combo_agg.currentText()

        self.engine.filter_and_aggregate(start_date=s_date, end_date=e_date, aggregation=agg)
        self._update_all_views()

    def _on_tariff_mode_changed(self, mode: str) -> None:
        if not self.engine.df_raw.empty:
            self.engine.rebuild_combined_dataset(
                default_import_tariff_pln=self.spin_tariff.value(),
                settlement_mode=mode,
            )
            self._on_filter_changed()

    def _update_all_views(self) -> None:
        m_name = self.engine.meter_source_name or "brak"
        pv_name = self.engine.pv_source_name or "brak"
        n_rows = len(self.engine.df_raw)
        mode = self.engine.settlement_mode
        self.lbl_data_status.setText(
            f"Źródła: Licznik [{m_name}] + PV [{pv_name}] | Okresy: {n_rows:,} | PSE: {mode}"
        )
        self._update_kpis()
        self._update_charts()
        self._update_table()

    def _update_kpis(self) -> None:
        kpis = self.engine.calculate_kpis()
        self.card_pv.set_value(f"{kpis.total_pv_kwh:,.1f}")
        self.card_import.set_value(f"{kpis.total_import_kwh:,.1f}")
        self.card_export.set_value(f"{kpis.total_export_kwh:,.1f}")
        self.card_con.set_value(f"{kpis.total_consumption_kwh:,.1f}")
        self.card_auto.set_value(f"{kpis.autoconsumption_ratio_pct:.1f}%")
        self.card_self.set_value(f"{kpis.self_sufficiency_ratio_pct:.1f}%")
        self.card_net.set_value(f"{kpis.net_grid_kwh:+,.1f}")
        self.card_fin.set_value(f"{kpis.net_financial_pln:+,.2f} zł")

    @staticmethod
    def _cache_legend_bboxes(figure: Figure, event) -> None:
        """Zapisuje prostokąt ekranowy każdej legendy po przerysowaniu wykresu."""
        renderer = event.renderer
        if renderer is None:
            return
        for ax in figure.axes:
            leg = ax.get_legend()
            ax._legend_bbox = leg.get_window_extent(renderer) if leg is not None else None

    def _on_chart_hover(self, canvas: FigureCanvasQTAgg, event) -> None:
        """Przesuwa legendę na przeciwną stronę wykresu po najechaniu kursorem."""
        ax = event.inaxes
        if ax is None or event.x is None or event.y is None:
            return
        bbox = getattr(ax, "_legend_bbox", None)
        if bbox is None or not bbox.contains(event.x, event.y):
            return
        leg = ax.get_legend()
        if leg is None:
            return
        # Zablokuj ponowne wywołanie do czasu zakończenia pojedynczego przerysowania
        ax._legend_bbox = None
        current_side = getattr(ax, "_legend_side", "right")
        new_side = "left" if current_side == "right" else "right"
        leg.set_loc("upper left" if new_side == "left" else "upper right")
        ax._legend_side = new_side
        canvas.draw_idle()

    def _update_charts(self) -> None:
        df = self.engine.df_processed
        self.figure.clear()

        if df.empty:
            self.canvas.draw()
            return

        axes = self.figure.subplots(3, 1, sharex=True)
        self.figure.subplots_adjust(top=0.95, bottom=0.10, left=0.08, right=0.96, hspace=0.30)

        # Wykres 1: Profile energii
        ax1 = axes[0]
        if "pv_energy_kwh" in df.columns:
            ax1.plot(df["timestamp"], df["pv_energy_kwh"], label="Produkcja PV (kWh)", color="#2f855a", lw=1.6)
        if "consumption_kwh" in df.columns:
            ax1.plot(df["timestamp"], df["consumption_kwh"], label="Zużycie całkowite (kWh)", color="#dd6b20", lw=1.4)
        if "import_kwh" in df.columns:
            ax1.plot(df["timestamp"], df["import_kwh"], label="Pobór z sieci (Import) (kWh)", color="#e53e3e", lw=1.1, linestyle="--")
        if "export_kwh" in df.columns:
            ax1.plot(df["timestamp"], df["export_kwh"], label="Oddanie do sieci (Export) (kWh)", color="#3182ce", lw=1.1, linestyle=":")
        ax1.set_ylabel("Energia [kWh]")
        ax1.set_title("Bilans przepływów energii (Produkcja, Zużycie, Wymiana z siecią)", fontsize=11, fontweight="bold")
        ax1.grid(True, linestyle=":", alpha=0.6)
        ax1.legend(loc="upper right", framealpha=0.8, fontsize=8)

        # Wykres 2: Bilans Import vs Export vs Autokonsumpcja
        ax2 = axes[1]
        if len(df) > 500:
            if "autoconsumption_kwh" in df.columns:
                ax2.plot(df["timestamp"], df["autoconsumption_kwh"], label="Autokonsumpcja", color="#805ad5", lw=1.2)
            if "export_kwh" in df.columns:
                ax2.plot(df["timestamp"], df["export_kwh"], label="Export (Sieć)", color="#3182ce", lw=1.2)
        else:
            width_days = 0.8
            if len(df) > 1:
                diff_sec = (df["timestamp"].iloc[1] - df["timestamp"].iloc[0]).total_seconds()
                width_days = max(0.01, diff_sec / 86400.0 * 0.7)

            if "autoconsumption_kwh" in df.columns:
                ax2.bar(df["timestamp"], df["autoconsumption_kwh"], width=width_days, label="Autokonsumpcja", color="#805ad5", alpha=0.85)
            if "export_kwh" in df.columns:
                bottom = df["autoconsumption_kwh"] if "autoconsumption_kwh" in df else 0
                ax2.bar(df["timestamp"], df["export_kwh"], bottom=bottom, width=width_days, label="Export (Sieć)", color="#3182ce", alpha=0.85)
        ax2.set_ylabel("Energia [kWh]")
        ax2.set_title("Wykorzystanie wyprodukowanej energii", fontsize=11, fontweight="bold")
        ax2.grid(True, linestyle=":", alpha=0.6)
        ax2.legend(loc="upper right", framealpha=0.8, fontsize=8)

        # Wykres 3: Rynkowe ceny energii PSE (RCE / RCEm / RCE-d)
        ax3 = axes[2]
        mode = self.engine.settlement_mode
        if "rce_price_pln_kwh" in df.columns:
            rce_mwh = df["rce_price_pln_kwh"] * 1000.0
            ax3.plot(df["timestamp"], rce_mwh, label=f"Stawka rozliczeniowa [{mode}]", color="#319795", lw=1.6)
            ax3.axhline(0, color="gray", linestyle="--", lw=0.8)
        ax3.set_ylabel("Cena [zł/MWh]")
        ax3.set_title(f"Rozliczeniowa cena rynkowa energii PSE: {mode}", fontsize=11, fontweight="bold")
        ax3.grid(True, linestyle=":", alpha=0.6)
        ax3.legend(loc="upper right", framealpha=0.8, fontsize=8)

        self.canvas.draw()

    def _update_table(self) -> None:
        df = self.engine.df_processed
        if df.empty:
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
            return

        cols = [
            "timestamp",
            "pv_energy_kwh",
            "import_kwh",
            "export_kwh",
            "consumption_kwh",
            "autoconsumption_kwh",
            "rce_price_pln_kwh",
            "export_value_pln",
            "import_cost_pln",
        ]
        active_cols = [c for c in cols if c in df.columns]

        max_rows = 1000
        display_df = df.tail(max_rows) if len(df) > max_rows else df

        headers_pl = {
            "timestamp": "Data / Czas",
            "pv_energy_kwh": "PV (kWh)",
            "import_kwh": "Import (kWh)",
            "export_kwh": "Export (kWh)",
            "consumption_kwh": "Zużycie (kWh)",
            "autoconsumption_kwh": "Autokons. (kWh)",
            "rce_price_pln_kwh": "RCE (zł/kWh)",
            "export_value_pln": "Przychód (zł)",
            "import_cost_pln": "Koszt (zł)",
        }

        self.table.setRowCount(len(display_df))
        self.table.setColumnCount(len(active_cols))
        self.table.setHorizontalHeaderLabels([headers_pl.get(c, c) for c in active_cols])

        for r_idx, (_, row) in enumerate(display_df.iterrows()):
            for c_idx, col in enumerate(active_cols):
                val = row[col]
                if col == "timestamp":
                    text = str(val)
                elif col == "rce_price_pln_kwh":
                    text = f"{val:.4f}"
                else:
                    text = f"{val:.3f}"
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r_idx, c_idx, item)

        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

    def _on_search_table(self, query: str) -> None:
        query_lower = query.strip().lower()
        for row in range(self.table.rowCount()):
            match = False
            for col in range(self.table.columnCount()):
                item = self.table.item(row, col)
                if item and query_lower in item.text().lower():
                    match = True
                    break
            self.table.setRowHidden(row, not match)

    def _on_export_csv(self) -> None:
        fn, _ = QFileDialog.getSaveFileName(self, "Zapisz bilans energii jako CSV", "bilans_energii.csv", "Pliki CSV (*.csv)")
        if fn:
            try:
                self.engine.export_csv(fn)
                QMessageBox.information(self, "Sukces", f"Zapisano raport CSV: {fn}")
            except Exception as e:
                QMessageBox.critical(self, "Błąd", f"Nie udało się zapisać pliku: {e}")

    def _on_live_source_changed(self, text: str) -> None:
        is_api = text.startswith("API")
        self.txt_project.setEnabled(is_api)
        if is_api:
            if not self.txt_host.text().strip().startswith("https://"):
                self.txt_host.setText(DEFAULT_TAU2C_BASE_URL)
        else:
            if "tau2c.top" in self.txt_host.text():
                self.txt_host.setText("http://192.168.0.48")

    def _toggle_live_logger(self) -> None:
        if self.logger_worker and self.logger_worker.isRunning():
            self.logger_worker.stop()
            self.logger_worker.wait()
            self.logger_worker = None
            self.btn_live_toggle.setText("Rozpocznij monitorowanie")
            self.btn_live_toggle.setStyleSheet("background-color: #2b6cb0; color: white; font-weight: bold; padding: 6px 12px;")
        else:
            host = self.txt_host.text().strip()
            interval = self.spin_interval.value()
            is_api = self.combo_live_source.currentText().startswith("API")
            source_mode = "api" if is_api else "lan"
            project = self.txt_project.text().strip() or DEFAULT_TAU2C_PROJECT
            self.logger_worker = LiveLoggerWorker(
                base_url=host,
                interval=interval,
                source_mode=source_mode,
                project=project,
            )
            self.logger_worker.new_reading.connect(self._on_live_reading)
            self.logger_worker.log_message.connect(lambda msg: print(f"[LIVE] {msg}"))
            self.logger_worker.start()
            self.btn_live_toggle.setText("Zatrzymaj monitor")
            self.btn_live_toggle.setStyleSheet("background-color: #c53030; color: white; font-weight: bold; padding: 6px 12px;")

    def _populate_live_cards_from_df(self, df_live: pd.DataFrame) -> None:
        if df_live.empty:
            return
        last = df_live.iloc[-1]
        p_tot = float(last.get("power_total_w", 0.0) or 0.0)
        p1 = float(last.get("power_l1_w", 0.0) or 0.0)
        p2 = float(last.get("power_l2_w", 0.0) or 0.0)
        p3 = float(last.get("power_l3_w", 0.0) or 0.0)
        v1 = float(last.get("voltage_l1_v", 0.0) or 0.0)
        v2 = float(last.get("voltage_l2_v", 0.0) or 0.0)
        v3 = float(last.get("voltage_l3_v", 0.0) or 0.0)
        i1 = float(last.get("current_l1_a", 0.0) or 0.0)
        i2 = float(last.get("current_l2_a", 0.0) or 0.0)
        i3 = float(last.get("current_l3_a", 0.0) or 0.0)
        imp_kwh = float(last.get("import_total_wh", 0.0) or 0.0) / 1000.0
        exp_kwh = float(last.get("export_total_wh", 0.0) or 0.0) / 1000.0

        self.live_power.set_value(f"{p_tot:.1f} W")
        self.live_l1.set_value(f"{p1:.0f}W | {v1:.1f}V | {i1:.2f}A")
        self.live_l2.set_value(f"{p2:.0f}W | {v2:.1f}V | {i2:.2f}A")
        self.live_l3.set_value(f"{p3:.0f}W | {v3:.1f}V | {i3:.2f}A")
        self.live_imp.set_value(f"{imp_kwh:,.2f}")
        self.live_exp.set_value(f"{exp_kwh:,.2f}")

    def _update_live_chart(self) -> None:
        df = self.live_history_df
        self.live_figure.clear()
        if df.empty:
            self.live_canvas.draw()
            return

        axes = self.live_figure.subplots(2, 1, sharex=True)
        self.live_figure.subplots_adjust(top=0.92, bottom=0.14, left=0.08, right=0.96, hspace=0.35)

        ax_p = axes[0]
        if "power_total_w" in df.columns:
            ax_p.plot(df["timestamp"], df["power_total_w"], label="Moc całkowita [W]", color="#2b6cb0", lw=1.4)
            ax_p.axhline(0, color="gray", linestyle="--", lw=0.7)
        ax_p.set_ylabel("Moc [W]")
        ax_p.set_title("Monitor na żywo — moc całkowita i napięcia faz (ostatnie 48h z api.tau2c.top)", fontsize=10, fontweight="bold")
        ax_p.grid(True, linestyle=":", alpha=0.6)
        ax_p.legend(loc="upper right", fontsize=8)

        ax_v = axes[1]
        for col, lbl, clr in [
            ("voltage_l1_v", "L1 [V]", "#e53e3e"),
            ("voltage_l2_v", "L2 [V]", "#2f855a"),
            ("voltage_l3_v", "L3 [V]", "#805ad5"),
        ]:
            if col in df.columns and df[col].notna().any():
                ax_v.plot(df["timestamp"], df[col], label=lbl, color=clr, lw=1.1)
        ax_v.axhline(253.0, color="#c53030", linestyle="--", lw=0.8, label="Limit 253 V")
        ax_v.set_ylabel("Napięcie [V]")
        ax_v.grid(True, linestyle=":", alpha=0.6)
        ax_v.legend(loc="upper right", fontsize=8, ncol=4)

        self.live_canvas.draw()

    def _on_live_reading(self, reading: dict) -> None:
        p_tot = reading["power_total_w"]
        p1 = reading["power_l1_w"]
        p2 = reading["power_l2_w"]
        p3 = reading["power_l3_w"]
        v1 = reading["voltage_l1_v"]
        v2 = reading["voltage_l2_v"]
        v3 = reading["voltage_l3_v"]
        i1 = reading["current_l1_a"]
        i2 = reading["current_l2_a"]
        i3 = reading["current_l3_a"]

        imp_kwh = reading["import_total_wh"] / 1000.0
        exp_kwh = reading["export_total_wh"] / 1000.0

        self.live_power.set_value(f"{p_tot:.1f} W")
        self.live_l1.set_value(f"{p1:.0f}W | {v1:.1f}V | {i1:.2f}A")
        self.live_l2.set_value(f"{p2:.0f}W | {v2:.1f}V | {i2:.2f}A")
        self.live_l3.set_value(f"{p3:.0f}W | {v3:.1f}V | {i3:.2f}A")
        self.live_imp.set_value(f"{imp_kwh:,.2f}")
        self.live_exp.set_value(f"{exp_kwh:,.2f}")

        # Dopisz punkt do wykresu na żywo (utrzymuj okno 48h)
        new_row = pd.DataFrame([{
            "timestamp": pd.to_datetime(reading["timestamp"]),
            "power_total_w": p_tot,
            "voltage_l1_v": v1,
            "voltage_l2_v": v2,
            "voltage_l3_v": v3,
        }])
        if self.live_history_df.empty:
            self.live_history_df = new_row
        else:
            self.live_history_df = pd.concat([self.live_history_df, new_row], ignore_index=True)
            cutoff = self.live_history_df["timestamp"].max() - pd.Timedelta(hours=48)
            self.live_history_df = self.live_history_df[self.live_history_df["timestamp"] >= cutoff].reset_index(drop=True)
        self._update_live_chart()

        # Wstawienie wiersza do tabeli na żywo
        self.live_table.insertRow(0)
        self.live_table.setItem(0, 0, QTableWidgetItem(reading["timestamp"]))
        self.live_table.setItem(0, 1, QTableWidgetItem(f"{p_tot:.1f}"))
        self.live_table.setItem(0, 2, QTableWidgetItem(f"{p1:.1f}"))
        self.live_table.setItem(0, 3, QTableWidgetItem(f"{p2:.1f}"))
        self.live_table.setItem(0, 4, QTableWidgetItem(f"{p3:.1f}"))
        self.live_table.setItem(0, 5, QTableWidgetItem(f"{imp_kwh:.3f}"))
        self.live_table.setItem(0, 6, QTableWidgetItem(f"{exp_kwh:.3f}"))
        self.live_table.setItem(0, 7, QTableWidgetItem(f"{v1:.1f} / {v2:.1f} / {v3:.1f}"))

        if self.live_table.rowCount() > 50:
            self.live_table.removeRow(self.live_table.rowCount() - 1)

    def closeEvent(self, event) -> None:
        if self.logger_worker and self.logger_worker.isRunning():
            self.logger_worker.stop()
            self.logger_worker.wait()
        if self.sync_worker and self.sync_worker.isRunning():
            self.sync_worker.wait()
        super().closeEvent(event)


def launch_app() -> None:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    launch_app()
