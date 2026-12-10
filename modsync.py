"""
ModSync — перенос Fabric-модов на другую версию Minecraft через Modrinth.
Зависимости: pip install customtkinter requests
Запуск: python modsync.py
"""

import hashlib
import json
import os
import queue
import re
import shutil
import threading
import zipfile
from pathlib import Path
from urllib.parse import quote

import requests
import customtkinter as ctk
from tkinter import filedialog, messagebox, ttk

API = "https://api.modrinth.com/v2"
HEADERS = {
    "User-Agent": "ModSync/0.1 (local mod migration utility)",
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
        rank = {"release": 0, "beta": 1, "alpha": 2}
        versions.sort(key=lambda v: (rank.get(v.get("version_type", "release"), 3), v.get("date_published", "")), reverse=False)
        version = versions[0]
        files = version.get("files", [])
        if not files:
            return None
        primary = next((f for f in files if f.get("primary")), files[0])
        return {"version": version, "file": primary}


class ModSyncApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("ModSync — Fabric Mod Migrator")
        self.geometry("1000x720")
        self.minsize(820, 600)
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("green")

        self.source_var = ctk.StringVar()
        self.output_var = ctk.StringVar()
        self.version_var = ctk.StringVar(value="1.21.1")
        self.status_queue = queue.Queue()
        self.worker_running = False
        self.results = []

        self._build_ui()
        self.after(120, self._poll_queue)

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        header = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 8))
        ctk.CTkLabel(header, text="ModSync", font=ctk.CTkFont(size=30, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(
            header, text="Перенос Fabric-модов на выбранную версию Minecraft",
            text_color="gray70", font=ctk.CTkFont(size=13)
        ).pack(anchor="w", pady=(2, 0))

        settings = ctk.CTkFrame(self, corner_radius=14)
        settings.grid(row=1, column=0, sticky="ew", padx=24, pady=10)
        settings.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(settings, text="Исходная папка mods").grid(row=0, column=0, padx=16, pady=(16, 8), sticky="w")
        ctk.CTkEntry(settings, textvariable=self.source_var, placeholder_text="Выбери папку с исходными .jar").grid(row=0, column=1, padx=8, pady=(16, 8), sticky="ew")
        ctk.CTkButton(settings, text="Обзор", width=100, command=self.pick_source).grid(row=0, column=2, padx=16, pady=(16, 8))

        ctk.CTkLabel(settings, text="Папка результата").grid(row=1, column=0, padx=16, pady=8, sticky="w")
        ctk.CTkEntry(settings, textvariable=self.output_var, placeholder_text="Куда сохранить новые .jar").grid(row=1, column=1, padx=8, pady=8, sticky="ew")
        ctk.CTkButton(settings, text="Обзор", width=100, command=self.pick_output).grid(row=1, column=2, padx=16, pady=8)

        ctk.CTkLabel(settings, text="Minecraft").grid(row=2, column=0, padx=16, pady=(8, 16), sticky="w")
        ctk.CTkEntry(settings, textvariable=self.version_var, width=150).grid(row=2, column=1, padx=8, pady=(8, 16), sticky="w")
        ctk.CTkLabel(settings, text="Загрузчик: Fabric  •  Источник: Modrinth", text_color="gray70").grid(row=2, column=2, padx=16, pady=(8, 16), sticky="e")

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=2, column=0, sticky="ew", padx=24, pady=(4, 8))
        self.start_button = ctk.CTkButton(actions, text="Найти и скачать моды", height=40, command=self.start)
        self.start_button.pack(side="left")
        self.progress = ctk.CTkProgressBar(actions, mode="indeterminate", width=180)
        self.progress.pack(side="left", padx=16)
        self.progress.set(0)
        self.status_label = ctk.CTkLabel(actions, text="Готов к работе", text_color="gray70")
        self.status_label.pack(side="left")

        body = ctk.CTkFrame(self, corner_radius=14)
        body.grid(row=3, column=0, sticky="nsew", padx=24, pady=(4, 10))
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(body, text="Результаты", font=ctk.CTkFont(size=17, weight="bold")).grid(row=0, column=0, padx=16, pady=(14, 8), sticky="w")

        columns = ("source", "status", "details")
        self.table = ttk.Treeview(body, columns=columns, show="headings", height=12)
        self.table.heading("source", text="Исходный мод")
        self.table.heading("status", text="Результат")
        self.table.heading("details", text="Подробности")
        self.table.column("source", width=240)
        self.table.column("status", width=190)
        self.table.column("details", width=440)
        self.table.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 8))
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.table.yview)
        scroll.grid(row=1, column=1, sticky="ns", pady=(0, 8))
        self.table.configure(yscrollcommand=scroll.set)

        bottom = ctk.CTkFrame(body, fg_color="transparent")
        bottom.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 12))
        self.summary_label = ctk.CTkLabel(bottom, text="Пока нет результатов", text_color="gray70")
        self.summary_label.pack(side="left")
        ctk.CTkButton(bottom, text="Сохранить отчёт", width=130, command=self.save_report).pack(side="right")

        note = ctk.CTkLabel(
            self,
            text="Исходные файлы не изменяются. Результат записывается в отдельную папку.",
            text_color="gray60", font=ctk.CTkFont(size=11)
        )
        note.grid(row=4, column=0, padx=24, pady=(0, 12), sticky="w")

    def pick_source(self):
        path = filedialog.askdirectory(title="Выбери исходную папку mods")
        if path:
            self.source_var.set(path)
            if not self.output_var.get():
                self.output_var.set(str(Path(path).parent / "ModSync_Output"))

    def pick_output(self):
        path = filedialog.askdirectory(title="Выбери папку для результата")
        if path:
            self.output_var.set(path)

    def start(self):
        if self.worker_running:
            return
        source = Path(self.source_var.get()).expanduser()
        output = Path(self.output_var.get()).expanduser()
        version = self.version_var.get().strip()
        if not source.is_dir():
            messagebox.showerror("Нет исходной папки", "Выбери существующую папку mods.")
            return
        if not version or not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", version):
            messagebox.showerror("Неверная версия", "Укажи версию Minecraft, например 1.21.1.")
            return
        if source.resolve() == output.resolve():
            messagebox.showerror("Небезопасная папка", "Папка результата должна отличаться от исходной.")
            return
        jars = list(source.glob("*.jar"))
        if not jars:
            messagebox.showinfo("Нет модов", "В выбранной папке не найдены .jar файлы.")
            return
        output.mkdir(parents=True, exist_ok=True)
        self.results.clear()
        for item in self.table.get_children():
            self.table.delete(item)
        self.worker_running = True
        self.start_button.configure(state="disabled")
        self.progress.start()
        self.status_label.configure(text=f"Обработка: 0 / {len(jars)}")
        thread = threading.Thread(target=self._worker, args=(jars, output, version), daemon=True)
        thread.start()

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
                            "details": f"Проект: {project.get('title', project['id'])}; нет файла Fabric для Minecraft {target_version}."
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
                            "details": f"{project.get('title', project['id'])} → {filename}"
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
                    self.table.insert("", "end", values=(payload["source"], payload["status"], payload["details"]))
                elif kind == "progress":
                    current, total = payload
                    self.status_label.configure(text=f"Обработано: {current} / {total}")
                elif kind == "done":
                    self.worker_running = False
                    self.progress.stop()
                    self.start_button.configure(state="normal")
                    counts = {}
                    for row in self.results:
                        counts[row["status"]] = counts.get(row["status"], 0) + 1
                    downloaded = counts.get("Скачано", 0)
                    missing = counts.get("Не найдено на Modrinth", 0)
                    incompatible = counts.get("Нет версии для цели", 0)
                    self.summary_label.configure(
                        text=f"Скачано: {downloaded}   •   Не найдено: {missing}   •   Нет версии: {incompatible}"
                    )
                    self.status_label.configure(text="Готово")
        except queue.Empty:
            pass
        self.after(120, self._poll_queue)

    def save_report(self):
        if not self.results:
            messagebox.showinfo("Нет отчёта", "Сначала запусти поиск модов.")
            return
        path = filedialog.asksaveasfilename(
            title="Сохранить отчёт", defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("JSON", "*.json")]
        )
        if not path:
            return
        if path.lower().endswith(".json"):
            Path(path).write_text(json.dumps(self.results, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            import csv
            with open(path, "w", newline="", encoding="utf-8-sig") as file:
                writer = csv.DictWriter(file, fieldnames=["source", "status", "details"])
                writer.writeheader()
                writer.writerows(self.results)
        messagebox.showinfo("Готово", f"Отчёт сохранён:\n{path}")


if __name__ == "__main__":
    app = ModSyncApp()
    app.mainloop()
