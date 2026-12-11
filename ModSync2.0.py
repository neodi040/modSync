import hashlib
import json
import os
import queue
import re
import shutil
import sys
import ctypes
import threading
import zipfile
from pathlib import Path
from urllib.parse import quote

import requests


API = "https://api.modrinth.com/v2"
HEADERS = {
    "User-Agent": "ModSync/2.0 (local mod migration utility)",
    "Accept": "application/json",
}
TIMEOUT = 25


def clean_name(value: str) -> str:
    value = re.sub(r"\.jar$", "", value, flags=re.I)
    value = re.sub(r"[-_+ ]?(fabric|forge|neoforge|quilt)", " ", value, flags=re.I)
    value = re.sub(r"\b(mc)?1\.\d+(?:\.\d+)?\b", " ", value, flags=re.I)
    value = re.sub(r"[^a-zA-Z0-9]+", " ", value).strip().lower()
    return re.sub(r"\s+", " ", value)


def read_mod_metadata(jar_path: Path) -> dict:
    """Читает стандартный Fabric metadata; поддерживает вложенный jar."""
    try:
        with zipfile.ZipFile(jar_path) as zf:
            names = zf.namelist()
            metadata_name = next(
                (n for n in names if n == "fabric.mod.json" or n.endswith("/fabric.mod.json")),
                None,
            )
            if metadata_name:
                data = json.loads(zf.read(metadata_name).decode("utf-8-sig"))
                return {
                    "id": str(data.get("id", "")).strip(),
                    "name": str(data.get("name", "")).strip(),
                    "version": str(data.get("version", "")).strip(),
                }
    except (zipfile.BadZipFile, OSError, json.JSONDecodeError, UnicodeDecodeError):
        pass
    return {}


def sha1_file(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ModrinthClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)

    def get_json(self, url, params=None):
        response = self.session.get(url, params=params, timeout=TIMEOUT)
        response.raise_for_status()
        return response.json()

    def exact_hash_lookup(self, sha1):
        # Если файл уже есть на Modrinth, API может сразу вернуть его проект/версию.
        url = f"{API}/version_file/{sha1}"
        response = self.session.get(url, params={"algorithm": "sha1"}, timeout=TIMEOUT)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def search_project(self, mod_id, mod_name, filename):
        # ID обычно наиболее точен; затем пробуем display name и имя файла.
        queries = []
        for value in (mod_id, mod_name, clean_name(filename)):
            value = (value or "").strip()
            if value and value.lower() not in [q.lower() for q in queries]:
                queries.append(value)

        best = None
        best_score = -1
        for query in queries:
            data = self.get_json(
                f"{API}/search",
                params={"query": query, "facets": json.dumps([["project_type:mod"]]), "limit": 10},
            )
            hits = data.get("hits", [])
            for hit in hits:
                title = hit.get("title", "")
                slug = hit.get("slug", "")
                hit_id = hit.get("project_id", "")
                score = 0
                if mod_id and slug.lower() == mod_id.lower():
                    score += 100
                if mod_id and hit_id.lower() == mod_id.lower():
                    score += 100
                if mod_name and clean_name(title) == clean_name(mod_name):
                    score += 80
                if clean_name(filename) and clean_name(title) in clean_name(filename):
                    score += 20
                # Не выбираем случайный проект только потому, что API вернул его первым.
                if score > best_score:
                    best, best_score = hit, score
            if best_score >= 80:
                break
        return best if best_score >= 20 else None

    def compatible_version(self, project_id, minecraft_version):
        versions = self.get_json(
            f"{API}/project/{quote(project_id, safe='')}/version",
            params={
                "loaders": json.dumps(["fabric"]),
                "game_versions": json.dumps([minecraft_version]),
            },
        )
        if not versions:
            return None
        # Сначала стабильный релиз, затем beta/alpha.
        # Внутри каждого типа выбираем самый свежий опубликованный файл.
        # Сортировка должна быть стабильной: сначала дата по убыванию,
        # затем приоритет типа версии (release перед beta и alpha).
        rank = {"release": 0, "beta": 1, "alpha": 2}
        versions.sort(key=lambda v: v.get("date_published", ""), reverse=True)
        versions.sort(key=lambda v: rank.get(v.get("version_type", "release"), 3))
        version = versions[0]
        files = version.get("files", [])
        if not files:
            return None
        primary = next((f for f in files if f.get("primary")), files[0])
        return {"version": version, "file": primary}



def resource_path(relative_path: str) -> str:
    """Возвращает путь к ресурсу и в обычном запуске, и внутри PyInstaller."""
    base_path = getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)
    return str(Path(base_path) / relative_path)


from PySide6.QtCore import Qt, QTimer, QSettings, QUrl
from PySide6.QtGui import QFont, QDesktopServices, QColor, QIcon
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFrame, QLabel, QPushButton,
    QLineEdit, QFileDialog, QMessageBox, QVBoxLayout, QHBoxLayout,
    QGridLayout, QStackedWidget, QTableWidget, QTableWidgetItem,
    QHeaderView, QProgressBar, QComboBox, QSizePolicy, QTextEdit, QListWidget,
    QColorDialog,
)


THEMES = {
    "Тёмная · зелёная": {
        "window": "#090b0a", "sidebar": "#0d100e", "panel": "#151916",
        "panel_alt": "#1c211e", "border": "#252d28", "text": "#f4f7f5",
        "muted": "#9ba69f", "accent": "#16b85b", "accent_hover": "#11984a",
        "selection": "#173b27", "input": "#101512", "table_alt": "#111713",
    },
    "Тёмная · синяя": {
        "window": "#090b10", "sidebar": "#0d1119", "panel": "#151b26",
        "panel_alt": "#1d2634", "border": "#293547", "text": "#f3f6fb",
        "muted": "#9ba9bc", "accent": "#438cff", "accent_hover": "#2d73df",
        "selection": "#1b3457", "input": "#101722", "table_alt": "#111925",
    },
    "Тёмная · фиолетовая": {
        "window": "#0d0a11", "sidebar": "#120e18", "panel": "#1b1524",
        "panel_alt": "#261d32", "border": "#382a48", "text": "#f7f3fb",
        "muted": "#aa9bb8", "accent": "#a66bfa", "accent_hover": "#8c50df",
        "selection": "#392454", "input": "#15101d", "table_alt": "#17121f",
    },
    "Светлая": {
        "window": "#f2f5f3", "sidebar": "#e8eeea", "panel": "#ffffff",
        "panel_alt": "#f1f5f2", "border": "#d9e2dc", "text": "#17221b",
        "muted": "#68766d", "accent": "#12964b", "accent_hover": "#087b3a",
        "selection": "#d9f1e2", "input": "#f7faf8", "table_alt": "#f5f8f6",
    },
}


class ModSyncApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowIcon(QIcon(resource_path("icon.ico")))
        self.setWindowTitle("ModSync")
        self.resize(1180, 780)
        self.setMinimumSize(900, 650)

        self.settings = QSettings("ModSync", "ModSync")
        self.theme_name = self.settings.value("theme", "Тёмная · зелёная")
        self.custom_accent = self.settings.value("custom_accent", "#16b85b")
        if not QColor(self.custom_accent).isValid():
            self.custom_accent = "#16b85b"
        if self.theme_name not in (*THEMES.keys(), "Кастомная", "RGB"):
            self.theme_name = "Тёмная · зелёная"
        self.rgb_hue = 0

        self.source_var = ""
        self.output_var = ""
        self.version_var = "1.21.1"
        self.status_queue = queue.Queue()
        self.worker_running = False
        self.results = []
        self.run_info = {}
        self.report_path = None
        self.app_dir = Path.home() / ".modsync"
        self.reports_dir = self.app_dir / "Reports"
        self.history_file = self.app_dir / "history.json"
        self.history = self._load_history()
        self._build_ui()
        self.apply_theme()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll_queue)
        self.timer.start(120)

        self.rgb_timer = QTimer(self)
        self.rgb_timer.setInterval(70)
        self.rgb_timer.timeout.connect(self._advance_rgb_theme)
        if self.theme_name == "RGB":
            self.rgb_timer.start()

    def _build_ui(self):
        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(245)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(18, 24, 18, 20)
        side.setSpacing(8)

        brand = QLabel("▣  MODSYNC")
        brand.setObjectName("brand")
        side.addWidget(brand)
        version = QLabel("FABRIC MOD MIGRATOR  ·  V2.0")
        version.setObjectName("brandSub")
        side.addWidget(version)
        side.addSpacing(28)

        self.nav_buttons = []
        nav_items = [
            ("⌂", "Главная", 0),
            ("⇄", "Перенос модов", 1),
            ("☷", "Результаты", 2),
            ("▤", "История отчётов", 3),
        ]
        for glyph, label, index in nav_items:
            button = QPushButton(f"{glyph}   {label}")
            button.setObjectName("navButton")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda checked=False, i=index: self.show_page(i))
            side.addWidget(button)
            self.nav_buttons.append(button)

        side.addStretch(1)
        settings_btn = QPushButton("⚙   Настройки")
        settings_btn.setObjectName("navButton")
        settings_btn.clicked.connect(lambda: self.show_page(4))
        side.addWidget(settings_btn)
        self.nav_buttons.append(settings_btn)
        side.addWidget(QLabel("ModSync · локальное приложение"))

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_home_page())
        self.pages.addWidget(self._build_transfer_page())
        self.pages.addWidget(self._build_results_page())
        self.pages.addWidget(self._build_history_page())
        self.pages.addWidget(self._build_settings_page())

        root_layout.addWidget(self.sidebar)
        root_layout.addWidget(self.pages, 1)
        self.setCentralWidget(root)
        self.show_page(0)

    def _page_shell(self, title, subtitle):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(34, 30, 34, 28)
        layout.setSpacing(18)
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)
        sub = QLabel(subtitle)
        sub.setObjectName("muted")
        layout.addWidget(sub)
        return page, layout

    def _card(self, title=None):
        frame = QFrame()
        frame.setObjectName("panel")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        if title:
            label = QLabel(title)
            label.setObjectName("sectionTitle")
            layout.addWidget(label)
        return frame, layout

    def _build_home_page(self):
        page, layout = self._page_shell(
            "Главная", "Краткая сводка последнего переноса модов"
        )
        cards = QGridLayout()
        cards.setSpacing(14)
        self.home_downloaded = self._stat_card("0", "Скачано", "green")
        self.home_missing = self._stat_card("0", "Не найдено", "red")
        self.home_incompatible = self._stat_card("0", "Нет версии", "orange")
        cards.addWidget(self.home_downloaded, 0, 0)
        cards.addWidget(self.home_missing, 0, 1)
        cards.addWidget(self.home_incompatible, 0, 2)
        layout.addLayout(cards)

        recent, recent_layout = self._card("Последний перенос")
        self.home_summary = QLabel("Пока нет результатов. Перейди в «Перенос модов», чтобы начать.")
        self.home_summary.setObjectName("muted")
        self.home_summary.setWordWrap(True)
        recent_layout.addWidget(self.home_summary)
        go = QPushButton("Перейти к переносу модов  →")
        go.setObjectName("primaryButton")
        go.clicked.connect(lambda: self.show_page(1))
        recent_layout.addWidget(go, alignment=Qt.AlignLeft)
        layout.addWidget(recent)
        layout.addStretch(1)
        return page

    def _stat_card(self, value, caption, color):
        frame = QFrame()
        frame.setObjectName("statCard")
        box = QVBoxLayout(frame)
        box.setContentsMargins(20, 18, 20, 18)
        number = QLabel(value)
        number.setObjectName(f"stat{color.capitalize()}")
        number.setProperty("statValue", True)
        label = QLabel(caption)
        label.setObjectName("muted")
        box.addWidget(number)
        box.addWidget(label)
        frame.value_label = number
        return frame

    def _build_transfer_page(self):
        page, layout = self._page_shell(
            "Перенос модов", "Перенеси Fabric-моды на выбранную версию Minecraft через Modrinth"
        )
        paths, p_layout = self._card("Параметры переноса")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)

        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText("Выбери папку с исходными .jar")
        self.source_edit.setReadOnly(True)
        source_btn = QPushButton("Обзор")
        source_btn.clicked.connect(self.pick_source)
        grid.addWidget(QLabel("Исходная папка mods"), 0, 0)
        grid.addWidget(self.source_edit, 0, 1)
        grid.addWidget(source_btn, 0, 2)

        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("Куда сохранить новые .jar")
        self.output_edit.setReadOnly(True)
        output_btn = QPushButton("Обзор")
        output_btn.clicked.connect(self.pick_output)
        grid.addWidget(QLabel("Папка результата"), 1, 0)
        grid.addWidget(self.output_edit, 1, 1)
        grid.addWidget(output_btn, 1, 2)

        self.version_edit = QLineEdit("1.21.1")
        self.version_edit.setMaximumWidth(180)
        grid.addWidget(QLabel("Версия Minecraft"), 2, 0)
        grid.addWidget(self.version_edit, 2, 1, alignment=Qt.AlignLeft)
        grid.addWidget(QLabel("Загрузчик: Fabric   ·   Источник: Modrinth"), 2, 2)
        p_layout.addLayout(grid)
        layout.addWidget(paths)

        actions = QHBoxLayout()
        self.start_button = QPushButton("Найти и скачать моды")
        self.start_button.setObjectName("primaryButton")
        self.start_button.setMinimumHeight(42)
        self.start_button.clicked.connect(self.start)
        actions.addWidget(self.start_button)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.progress.setMaximumWidth(180)
        actions.addWidget(self.progress)
        self.status_label = QLabel("Готов к работе")
        self.status_label.setObjectName("muted")
        actions.addWidget(self.status_label)
        actions.addStretch(1)
        layout.addLayout(actions)

        result_card, result_layout = self._card("Результаты переноса")
        self.table = self._make_table()
        result_layout.addWidget(self.table, 1)
        footer = QHBoxLayout()
        self.summary_label = QLabel("Пока нет результатов")
        self.summary_label.setObjectName("muted")
        footer.addWidget(self.summary_label)
        footer.addStretch(1)
        report_btn = QPushButton("Открыть HTML-отчёт")
        report_btn.clicked.connect(self.open_report)
        footer.addWidget(report_btn)
        result_layout.addLayout(footer)
        layout.addWidget(result_card, 1)

        note = QLabel("Исходные файлы не изменяются. Результат записывается в отдельную папку.")
        note.setObjectName("muted")
        layout.addWidget(note)
        return page

    def _make_table(self):
        table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["Исходный мод", "Результат", "Подробности", "Modrinth"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        table.cellDoubleClicked.connect(lambda row, col, t=table: self._open_table_project(t, row))
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setFrameShape(QFrame.NoFrame)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        return table

    def _build_results_page(self):
        page, layout = self._page_shell("Результаты", "Результаты последнего запуска")
        card, box = self._card("Список модов")
        controls = QHBoxLayout()
        self.view_combo = QComboBox()
        self.view_combo.addItems(["Таблица", "Консоль"])
        self.view_combo.currentTextChanged.connect(self._set_result_view)
        self.filter_combo = QComboBox()
        self.filter_combo.addItems(["Все", "Скачано", "Не найдено", "Нет версии", "Ошибки"])
        self.filter_combo.currentTextChanged.connect(self.refresh_results_view)
        self.sort_combo = QComboBox()
        self.sort_combo.addItems(["Без сортировки", "А–Я", "Я–А", "По статусу"])
        self.sort_combo.currentTextChanged.connect(self.refresh_results_view)
        controls.addWidget(QLabel("Вид")); controls.addWidget(self.view_combo)
        controls.addSpacing(12); controls.addWidget(QLabel("Фильтр")); controls.addWidget(self.filter_combo)
        controls.addSpacing(12); controls.addWidget(QLabel("Сортировка")); controls.addWidget(self.sort_combo)
        controls.addStretch(1)
        box.addLayout(controls)
        self.results_stack = QStackedWidget()
        self.results_table = self._make_table()
        self.results_console = QTextEdit(); self.results_console.setReadOnly(True)
        self.results_stack.addWidget(self.results_table)
        self.results_stack.addWidget(self.results_console)
        box.addWidget(self.results_stack, 1)
        footer = QHBoxLayout()
        self.results_count = QLabel("Пока нет результатов"); self.results_count.setObjectName("muted")
        footer.addWidget(self.results_count); footer.addStretch(1)
        self.open_report_button = QPushButton("Открыть HTML-отчёт")
        self.open_report_button.setEnabled(False)
        self.open_report_button.clicked.connect(self.open_report)
        footer.addWidget(self.open_report_button)
        box.addLayout(footer)
        layout.addWidget(card, 1)
        return page

    def _build_history_page(self):
        page, layout = self._page_shell("История отчётов", "Сохранённые запуски ModSync")
        card, box = self._card("Сохранённые переносы")
        self.history_list = QListWidget()
        self.history_list.currentRowChanged.connect(self._history_selection_changed)
        box.addWidget(self.history_list, 1)
        actions = QHBoxLayout()
        self.history_open_button = QPushButton("Открыть HTML-отчёт")
        self.history_open_button.setEnabled(False)
        self.history_open_button.clicked.connect(self.open_selected_history_report)
        actions.addWidget(self.history_open_button); actions.addStretch(1)
        box.addLayout(actions)
        layout.addWidget(card, 1)
        self.refresh_history_view()
        return page

    def _build_settings_page(self):
        page, layout = self._page_shell("Настройки", "Внешний вид приложения")
        card, box = self._card("Цветовая тема")
        row = QHBoxLayout()
        label = QLabel("Цветовая гамма")
        self.theme_combo = QComboBox()
        self.theme_combo.addItems([*THEMES.keys(), "Кастомная", "RGB"])
        self.theme_combo.setCurrentText(self.theme_name)
        self.theme_combo.currentTextChanged.connect(self.change_theme)
        self.theme_combo.setMinimumWidth(230)
        row.addWidget(label)
        row.addStretch(1)
        row.addWidget(self.theme_combo)
        box.addLayout(row)

        color_row = QHBoxLayout()
        self.custom_color_button = QPushButton("Выбрать цвет акцента…")
        self.custom_color_button.clicked.connect(self.choose_custom_color)
        self.custom_color_button.setCursor(Qt.PointingHandCursor)
        self.custom_color_preview = QLabel("  ")
        self.custom_color_preview.setFixedSize(34, 30)
        self.custom_color_preview.setStyleSheet(f"background: {self.custom_accent}; border: 1px solid #647067; border-radius: 7px;")
        color_row.addWidget(self.custom_color_button)
        color_row.addWidget(self.custom_color_preview)
        color_row.addStretch(1)
        box.addLayout(color_row)

        hint = QLabel("Выбери готовую тему или настрой собственный акцентный цвет. Изменения сохраняются автоматически.")
        hint.setObjectName("muted")
        box.addWidget(hint)
        layout.addWidget(card)
        layout.addStretch(1)
        return page

    def show_page(self, index):
        self.pages.setCurrentIndex(index)
        for i, button in enumerate(self.nav_buttons):
            button.setProperty("active", i == index)
            button.style().unpolish(button)
            button.style().polish(button)

    def change_theme(self, name):
        if name == "Кастомная":
            self.rgb_timer.stop()
            self.choose_custom_color()
            return
        if name == "RGB":
            self.theme_name = name
            self.settings.setValue("theme", name)
            self.rgb_timer.start()
            self.apply_theme()
            return
        if name not in THEMES:
            return
        self.rgb_timer.stop()
        self.theme_name = name
        self.settings.setValue("theme", name)
        self.apply_theme()

    def _advance_rgb_theme(self):
        self.rgb_hue = (self.rgb_hue + 2) % 360
        self.apply_theme()

    def choose_custom_color(self):
        current = QColor(self.custom_accent)
        # Нативный системный picker: без встроенной нижней панели
        # дополнительных цветов Qt, с привычным квадратом градиента.
        chosen = QColorDialog.getColor(
            current, self, "Выбери акцентный цвет",
            QColorDialog.ColorDialogOption.ShowAlphaChannel
        )
        if not chosen.isValid():
            if hasattr(self, "theme_combo"):
                self.theme_combo.blockSignals(True)
                self.theme_combo.setCurrentText(self.theme_name)
                self.theme_combo.blockSignals(False)
            return

        self.custom_accent = chosen.name()
        self.theme_name = "Кастомная"
        self.settings.setValue("custom_accent", self.custom_accent)
        self.settings.setValue("theme", self.theme_name)
        if hasattr(self, "theme_combo"):
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentText(self.theme_name)
            self.theme_combo.blockSignals(False)
        self.apply_theme()

    def apply_theme(self):
        c = dict(THEMES.get(self.theme_name, THEMES["Тёмная · зелёная"]))
        if self.theme_name in ("Кастомная", "RGB"):
            accent = (
                QColor.fromHsv(self.rgb_hue, 235, 255)
                if self.theme_name == "RGB"
                else QColor(self.custom_accent)
            )

            # Подкрашиваем всю тёмную палитру оттенком выбранного цвета,
            # а не только кнопки. Смешивание сохраняет хороший контраст.
            def tint(base, amount):
                neutral = QColor(base)
                hue = QColor.fromHsv(
                    accent.hue() if accent.hue() >= 0 else 145,
                    max(35, accent.saturation()),
                    neutral.value(),
                )
                mixed = QColor(
                    round(neutral.red() * (1 - amount) + hue.red() * amount),
                    round(neutral.green() * (1 - amount) + hue.green() * amount),
                    round(neutral.blue() * (1 - amount) + hue.blue() * amount),
                )
                return mixed.name()

            c.update({
                "window": tint("#090b0a", 0.18),
                "sidebar": tint("#0d100e", 0.24),
                "panel": tint("#151916", 0.27),
                "panel_alt": tint("#1c211e", 0.32),
                "border": tint("#303832", 0.42),
                "input": tint("#101512", 0.30),
                "table_alt": tint("#111713", 0.30),
                "text": "#f4f7f5",
                "muted": tint("#9ba69f", 0.18),
                "accent": accent.name(),
                "accent_hover": accent.darker(118).name(),
                "selection": tint("#173b27", 0.55),
            })

        self.setStyleSheet(f"""
            QMainWindow, QWidget {{ background: {c['window']}; color: {c['text']}; font-family: 'Segoe UI'; font-size: 13px; border: 0; }}
            QLabel {{ background: transparent; border: 0; padding: 0; }}
            QFrame#sidebar {{ background: {c['sidebar']}; border-right: 1px solid {c['border']}; }}
            QLabel#brand {{ font-size: 25px; font-weight: 800; letter-spacing: 1px; }}
            QLabel#brandSub {{ color: {c['accent']}; font-size: 10px; font-weight: 700; }}
            QLabel#pageTitle {{ font-size: 29px; font-weight: 750; }}
            QLabel#sectionTitle {{ font-size: 17px; font-weight: 700; }}
            QLabel#muted {{ color: {c['muted']}; }}
            QFrame#panel, QFrame#statCard {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 15px; }}
            QFrame#statCard {{ background: {c['panel_alt']}; }}
            QLabel#statGreen {{ color: {c['accent']}; font-size: 42px; font-weight: 800; }}
            QLabel#statRed {{ color: #ef5555; font-size: 42px; font-weight: 800; }}
            QLabel#statOrange {{ color: #f08a32; font-size: 42px; font-weight: 800; }}
            QPushButton {{ background: {c['panel_alt']}; border: 1px solid {c['border']}; border-radius: 9px; padding: 9px 15px; }}
            QPushButton:hover {{ border-color: {c['accent']}; }}
            QPushButton#primaryButton {{ background: {c['accent']}; color: white; border: 0; font-weight: 700; padding: 11px 18px; }}
            QPushButton#primaryButton:hover {{ background: {c['accent_hover']}; }}
            QPushButton#navButton {{ text-align: left; background: transparent; border: 0; padding: 13px 12px; border-radius: 9px; font-size: 14px; }}
            QPushButton#navButton:hover {{ background: {c['panel_alt']}; }}
            QPushButton#navButton[active="true"] {{ color: {c['accent']}; background: {c['selection']}; font-weight: 700; }}
            QLineEdit, QComboBox {{ background: {c['input']}; border: 1px solid {c['border']}; border-radius: 8px; padding: 10px; selection-background-color: {c['selection']}; }}
            QLineEdit:focus, QComboBox:focus {{ border: 1px solid {c['accent']}; }}
            QComboBox QAbstractItemView {{ background: {c['panel']}; selection-background-color: {c['selection']}; border: 1px solid {c['border']}; outline: 0; padding: 4px; }}
            QScrollBar:vertical {{ background: {c['window']}; width: 10px; margin: 3px; border-radius: 5px; }}
            QScrollBar::handle:vertical {{ background: {c['border']}; min-height: 28px; border-radius: 5px; }}
            QScrollBar::handle:vertical:hover {{ background: {c['muted']}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar:horizontal {{ background: {c['window']}; height: 10px; margin: 3px; border-radius: 5px; }}
            QScrollBar::handle:horizontal {{ background: {c['border']}; min-width: 28px; border-radius: 5px; }}
            QScrollBar::handle:horizontal:hover {{ background: {c['muted']}; }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
            QTextEdit {{ background: {c['input']}; border: 1px solid {c['border']}; border-radius: 9px; padding: 10px; selection-background-color: {c['selection']}; }}
            QProgressBar {{ padding: 1px; }}
            QTableWidget {{ background: {c['panel']}; alternate-background-color: {c['table_alt']}; border: 0; border-radius: 9px; gridline-color: transparent; }}
            QTableWidget::item {{ border: 0; padding: 7px; }}
            QHeaderView {{ border: 0; }}
            QHeaderView::section {{ background: {c['panel_alt']}; color: {c['muted']}; border: 0; padding: 10px; font-weight: 700; }}
            QProgressBar {{ background: {c['panel_alt']}; border: 0; border-radius: 5px; height: 9px; text-align: center; }}
            QProgressBar::chunk {{ background: {c['accent']}; border-radius: 5px; }}
        """)
        if hasattr(self, "theme_combo") and self.theme_combo.currentText() != self.theme_name:
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentText(self.theme_name)
            self.theme_combo.blockSignals(False)
        if hasattr(self, "custom_color_preview"):
            self.custom_color_preview.setStyleSheet(
                f"background: {self.custom_accent}; border: 1px solid {c['border']}; border-radius: 7px;"
            )

    def pick_source(self):
        path = QFileDialog.getExistingDirectory(self, "Выбери исходную папку mods")
        if path:
            self.source_var = path
            self.source_edit.setText(path)
            if not self.output_var:
                self.output_var = str(Path(path).parent / "ModSync_Output")
                self.output_edit.setText(self.output_var)

    def pick_output(self):
        path = QFileDialog.getExistingDirectory(self, "Выбери папку для результата")
        if path:
            self.output_var = path
            self.output_edit.setText(path)

    def start(self):
        if self.worker_running:
            return
        source = Path(self.source_var).expanduser()
        output = Path(self.output_var).expanduser()
        version = self.version_edit.text().strip()
        if not source.is_dir():
            QMessageBox.critical(self, "Нет исходной папки", "Выбери существующую папку mods.")
            return
        if not version or not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", version):
            QMessageBox.critical(self, "Неверная версия", "Укажи версию Minecraft, например 1.21.1.")
            return
        if source.resolve() == output.resolve():
            QMessageBox.critical(self, "Небезопасная папка", "Папка результата должна отличаться от исходной.")
            return
        jars = list(source.glob("*.jar"))
        if not jars:
            QMessageBox.information(self, "Нет модов", "В выбранной папке не найдены .jar файлы.")
            return
        output.mkdir(parents=True, exist_ok=True)
        self.results.clear()
        self.run_info = {"target_version": version, "source": str(source), "output": str(output)}
        self.report_path = None
        self.open_report_button.setEnabled(False)
        self._clear_table(self.table)
        self._clear_table(self.results_table)
        self.results_console.clear()
        self.worker_running = True
        self.start_button.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, len(jars))
        self.progress.setValue(0)
        self.status_label.setText(f"Обработка: 0 / {len(jars)}")
        thread = threading.Thread(target=self._worker, args=(jars, output, version), daemon=True)
        thread.start()

    def _clear_table(self, table):
        table.setRowCount(0)

    def _add_result_row(self, table, payload):
        row = table.rowCount()
        table.insertRow(row)
        for col, key in enumerate(("source", "status", "details", "project_url")):
            value = payload.get(key, "")
            item = QTableWidgetItem("Открыть ↗" if key == "project_url" and value else (value or "—" if key == "project_url" else value))
            if key == "project_url" and value:
                item.setToolTip(value)
                item.setForeground(Qt.darkGreen if self.theme_name == "Светлая" else Qt.green)
            if col == 1:
                status = payload.get("status", "")
                if status == "Скачано":
                    item.setForeground(Qt.darkGreen if self.theme_name == "Светлая" else Qt.green)
                elif "Не найдено" in status:
                    item.setForeground(Qt.red)
                elif "Нет версии" in status:
                    item.setForeground(Qt.darkYellow if self.theme_name == "Светлая" else Qt.yellow)
            table.setItem(row, col, item)

    def _open_table_project(self, table, row):
        if row < 0 or row >= table.rowCount(): return
        visible = self.results if table is self.table else self._visible_results()
        if row < len(visible) and visible[row].get("project_url"):
            QDesktopServices.openUrl(QUrl(visible[row]["project_url"]))

    def _worker(self, jars, output, target_version):
        client = ModrinthClient()
        total = len(jars)
        for index, jar in enumerate(jars, 1):
            try:
                meta = read_mod_metadata(jar)
                mod_id = meta.get("id", "")
                mod_name = meta.get("name", "") or jar.stem
                sha1 = sha1_file(jar)

                project = None
                # Точное совпадение по хэшу — самый надёжный способ узнать исходный проект.
                try:
                    exact = client.exact_hash_lookup(sha1)
                    if exact:
                        project_id = exact.get("project_id")
                        if project_id:
                            project = client.get_json(f"{API}/project/{quote(project_id, safe='')}")
                except requests.RequestException:
                    pass

                if not project:
                    project = client.search_project(mod_id, mod_name, jar.name)

                if not project:
                    result = {
                        "source": jar.name, "status": "Не найдено на Modrinth",
                        "details": "По ID, названию и имени файла не найден уверенный результат."
                    }
                else:
                    compatible = client.compatible_version(project["id"], target_version)
                    if not compatible:
                        result = {
                            "source": mod_name, "status": "Нет версии для цели",
                            "details": f"Проект: {project.get('title', project['id'])}; нет файла Fabric для Minecraft {target_version}.",
                            "project_url": project.get("project_url") or f"https://modrinth.com/mod/{project.get('slug') or project['id']}"
                        }
                    else:
                        file_info = compatible["file"]
                        filename = Path(file_info["filename"]).name
                        destination = output / filename
                        # Не перезаписываем существующий файл с тем же именем.
                        if destination.exists():
                            destination = output / f"{destination.stem}_{project['id']}{destination.suffix}"
                        response = client.session.get(file_info["url"], timeout=60, stream=True)
                        response.raise_for_status()
                        temp_path = destination.with_suffix(destination.suffix + ".part")
                        with temp_path.open("wb") as stream:
                            for chunk in response.iter_content(1024 * 256):
                                if chunk:
                                    stream.write(chunk)
                        temp_path.replace(destination)
                        result = {
                            "source": mod_name, "status": "Скачано",
                            "details": f"{project.get('title', project['id'])} → {filename}",
                            "project_url": project.get("project_url") or f"https://modrinth.com/mod/{project.get('slug') or project['id']}"
                        }
            except requests.RequestException as exc:
                result = {"source": jar.name, "status": "Ошибка сети/API", "details": str(exc)[:220]}
            except Exception as exc:
                result = {"source": jar.name, "status": "Ошибка обработки", "details": str(exc)[:220]}

            self.status_queue.put(("result", result))
            self.status_queue.put(("progress", (index, total)))

        self.status_queue.put(("done", None))


    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.status_queue.get_nowait()
                if kind == "result":
                    self.results.append(payload)
                    self._add_result_row(self.table, payload)
                elif kind == "progress":
                    current, total = payload
                    self.progress.setRange(0, total)
                    self.progress.setValue(current)
                    self.status_label.setText(f"Обработано: {current} / {total}")
                elif kind == "done":
                    self.worker_running = False
                    self.progress.setVisible(False)
                    self.start_button.setEnabled(True)
                    counts = {}
                    for row in self.results:
                        counts[row["status"]] = counts.get(row["status"], 0) + 1
                    downloaded = counts.get("Скачано", 0)
                    missing = counts.get("Не найдено на Modrinth", 0)
                    incompatible = counts.get("Нет версии для цели", 0)
                    summary = f"Скачано: {downloaded}   ·   Не найдено: {missing}   ·   Нет версии: {incompatible}"
                    self.summary_label.setText(summary)
                    self.home_downloaded.value_label.setText(str(downloaded))
                    self.home_missing.value_label.setText(str(missing))
                    self.home_incompatible.value_label.setText(str(incompatible))
                    self.home_summary.setText(summary)
                    self.status_label.setText("Готово")
                    self.refresh_results_view()
                    self.run_info["finished_at"] = __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds")
                    self._finish_run()
        except queue.Empty:
            pass

    def _load_history(self):
        try:
            data = json.loads(self.history_file.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _save_history(self):
        self.app_dir.mkdir(parents=True, exist_ok=True)
        self.history_file.write_text(json.dumps(self.history, ensure_ascii=False, indent=2), encoding="utf-8")

    def _finish_run(self):
        try:
            self.reports_dir.mkdir(parents=True, exist_ok=True)
            stamp = __import__("datetime").datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            report = self.reports_dir / f"ModSync_Report_{stamp}.html"
            report.write_text(self._make_html_report(), encoding="utf-8")
            self.report_path = str(report)
            self.open_report_button.setEnabled(True)
            entry = {
                "finished_at": self.run_info.get("finished_at", ""),
                "target_version": self.run_info.get("target_version", ""),
                "source": self.run_info.get("source", ""),
                "output": self.run_info.get("output", ""),
                "report_path": str(report),
                "results": self.results,
            }
            self.history.insert(0, entry)
            self._save_history()
            self.refresh_history_view()
            self.show_page(2)
        except OSError as exc:
            QMessageBox.warning(self, "Отчёт не сохранён", f"Перенос завершён, но HTML-отчёт создать не удалось:\n{exc}")

    def _make_html_report(self):
        from html import escape
        from collections import Counter
        counts = Counter(row.get("status", "") for row in self.results)
        downloaded = counts.get("Скачано", 0)
        missing = counts.get("Не найдено на Modrinth", 0)
        no_version = counts.get("Нет версии для цели", 0)
        errors = sum(v for k, v in counts.items() if k.startswith("Ошибка"))
        rows = []
        for item in self.results:
            url = item.get("project_url", "")
            project = f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener">Открыть Modrinth ↗</a>' if url else "—"
            rows.append("<tr>" + "".join(f"<td>{escape(str(value))}</td>" for value in (item.get("source", ""), item.get("status", ""), item.get("details", ""))) + f"<td>{project}</td></tr>")
        date = escape(str(self.run_info.get("finished_at", "")))
        version = escape(str(self.run_info.get("target_version", "")))
        body = "\n".join(rows)
        return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ModSync — отчёт</title>
<style>
:root{{--bg:#0b100d;--panel:#151d18;--line:#29372e;--text:#edf5ef;--muted:#a3b2a7;--green:#20c76a}}*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:15px 'Segoe UI',Arial,sans-serif}}main{{max-width:1180px;margin:42px auto;padding:0 24px}}header{{margin-bottom:26px}}h1{{font-size:30px;margin:0 0 8px}}p,.muted{{color:var(--muted)}}.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:14px;margin:24px 0}}.card{{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:20px}}.num{{font-size:34px;font-weight:800;color:var(--green)}}.table-wrap{{overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:14px}}table{{width:100%;border-collapse:collapse;min-width:760px}}th,td{{padding:13px 15px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}}th{{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.06em}}a{{color:var(--green);text-decoration:none}}a:hover{{text-decoration:underline}}footer{{margin-top:22px;color:var(--muted);font-size:12px}}
</style></head><body><main><header><h1>▣ ModSync — отчёт о переносе</h1><p>Fabric · Minecraft {version} · {date}</p></header>
<section class="cards"><div class="card"><div class="num">{len(self.results)}</div><div>Всего модов</div></div><div class="card"><div class="num">{downloaded}</div><div>Скачано</div></div><div class="card"><div class="num">{missing}</div><div>Не найдено</div></div><div class="card"><div class="num">{no_version}</div><div>Нет версии</div></div><div class="card"><div class="num">{errors}</div><div>Ошибки</div></div></section>
<h2>Подробные результаты</h2><div class="table-wrap"><table><thead><tr><th>Исходный мод</th><th>Статус</th><th>Подробности</th><th>Проект</th></tr></thead><tbody>{body}</tbody></table></div><footer>Создано ModSync · Отчёт сохранён локально на этом компьютере.</footer></main></body></html>'''

    def _visible_results(self):
        rows = list(self.results)
        filt = self.filter_combo.currentText() if hasattr(self, "filter_combo") else "Все"
        if filt == "Скачано": rows = [r for r in rows if r.get("status") == "Скачано"]
        elif filt == "Не найдено": rows = [r for r in rows if "Не найдено" in r.get("status", "")]
        elif filt == "Нет версии": rows = [r for r in rows if "Нет версии" in r.get("status", "")]
        elif filt == "Ошибки": rows = [r for r in rows if r.get("status", "").startswith("Ошибка")]
        sort = self.sort_combo.currentText() if hasattr(self, "sort_combo") else "Без сортировки"
        if sort == "А–Я": rows.sort(key=lambda r: r.get("source", "").casefold())
        elif sort == "Я–А": rows.sort(key=lambda r: r.get("source", "").casefold(), reverse=True)
        elif sort == "По статусу": rows.sort(key=lambda r: (r.get("status", ""), r.get("source", "").casefold()))
        return rows

    def refresh_results_view(self, *_):
        if not hasattr(self, "results_stack"): return
        rows = self._visible_results()
        self.results_table.setRowCount(0)
        lines = ["ModSync · результаты переноса", "=" * 42]
        for row in rows:
            self._add_result_row(self.results_table, row)
            lines.append(f"[{row.get('status','')}] {row.get('source','')} — {row.get('details','')}")
            if row.get("project_url"):
                lines.append(f"  Modrinth: {row['project_url']}")
        self.results_console.setPlainText("\n".join(lines))
        self.results_count.setText(f"Показано: {len(rows)} из {len(self.results)}")

    def _set_result_view(self, mode):
        index = {"Таблица": 0, "Консоль": 1}.get(mode, 0)
        self.results_stack.setCurrentIndex(index)
        self.refresh_results_view()

    def refresh_history_view(self):
        if not hasattr(self, "history_list"): return
        self.history_list.clear()
        for entry in self.history:
            title = f"{entry.get('finished_at','Дата неизвестна')}  ·  Minecraft {entry.get('target_version','?')}  ·  {len(entry.get('results', []))} модов"
            self.history_list.addItem(title)
        self.history_open_button.setEnabled(False)

    def _history_selection_changed(self, index):
        if index < 0 or index >= len(self.history):
            self.history_open_button.setEnabled(False); return
        path = Path(self.history[index].get("report_path", ""))
        self.history_open_button.setEnabled(path.is_file())

    def open_selected_history_report(self):
        index = self.history_list.currentRow()
        if 0 <= index < len(self.history):
            path = Path(self.history[index].get("report_path", ""))
            if path.is_file(): QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_report(self):
        if self.report_path and Path(self.report_path).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.report_path))

    def save_report(self):
        self.open_report()


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "ModSync.Application"
            )
        except (AttributeError, OSError):
            pass

    app = QApplication([])
    app.setWindowIcon(QIcon(resource_path("icon.ico")))
    app.setFont(QFont("Segoe UI", 10))
    window = ModSyncApp()
    window.show()
    app.exec()
