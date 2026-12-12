#!/usr/bin/env python3
"""
Графическая оболочка для torrent_search.py.
Использует tkinter (он входит в Python), ничего дополнительно ставить не нужно,
кроме requests и pysocks (их ставит start.bat).

Файлы torrent_search.py и torrent_gui.py должны лежать в одной папке.
"""
import concurrent.futures as cf
import json
import os
import queue
import tempfile
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import torrent_search as ts

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(HERE, "settings.json")

SOURCE_TITLES = {
    "knaben": "Knaben (RuTracker, 1337x и др.)",
    "rutor": "Rutor",
    "apibay": "Pirate Bay",
    "torrents-csv": "torrents-csv",
    "yts": "YTS (фильмы)",
    "nyaa": "Nyaa (аниме)",
    "archive": "Internet Archive",
}


def load_settings():
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(data):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def build_proxy(kind, text):
    """Превращает '127.0.0.1:1080' в 'socks5h://127.0.0.1:1080' (или http://...)."""
    text = text.strip()
    if not text:
        return None
    if "://" in text:
        return text
    return ("socks5h://" if kind == "SOCKS5" else "http://") + text


class App:
    COLUMNS = (
        ("source", "Источник", 110, True),
        ("name", "Название", 560, True),
        ("seeders", "Сиды", 70, True),
        ("size", "Размер", 100, False),
    )

    def __init__(self, root):
        self.root = root
        root.title("Мультипоиск торрентов")
        root.geometry("1000x620")
        root.minsize(760, 420)

        self.settings = load_settings()
        self.queue = queue.Queue()
        self.results = []
        self.sort_col = "seeders"
        self.sort_rev = True
        self.busy = False
        self.current_proxy = None

        self._build_ui()
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.after(100, self._poll)
        self.query_entry.focus_set()

    # ------------------------------------------------------------ интерфейс
    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}

        # --- строка поиска
        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="Поиск:").pack(side="left")
        self.query_var = tk.StringVar()
        self.query_entry = ttk.Entry(top, textvariable=self.query_var, font=("Segoe UI", 11))
        self.query_entry.pack(side="left", fill="x", expand=True, padx=8)
        self.query_entry.bind("<Return>", self.start_search)
        self.search_btn = ttk.Button(top, text="Найти", command=self.start_search)
        self.search_btn.pack(side="left")

        # --- источники
        src = ttk.LabelFrame(self.root, text="Где искать")
        src.pack(fill="x", **pad)
        saved_sources = self.settings.get("sources", {})
        self.source_vars = {}
        for i, name in enumerate(ts.SOURCES):
            var = tk.BooleanVar(value=saved_sources.get(name, True))
            self.source_vars[name] = var
            ttk.Checkbutton(src, text=SOURCE_TITLES.get(name, name), variable=var).grid(
                row=i // 4, column=i % 4, padx=10, pady=3, sticky="w"
            )

        # --- прокси
        px = ttk.LabelFrame(self.root, text="Прокси (необязательно)")
        px.pack(fill="x", **pad)
        self.use_proxy = tk.BooleanVar(value=self.settings.get("use_proxy", False))
        ttk.Checkbutton(px, text="Использовать прокси", variable=self.use_proxy).grid(
            row=0, column=0, padx=8, pady=4, sticky="w"
        )
        self.proxy_kind = tk.StringVar(value=self.settings.get("proxy_kind", "SOCKS5"))
        ttk.Combobox(
            px, textvariable=self.proxy_kind, values=("SOCKS5", "HTTP"), width=8, state="readonly"
        ).grid(row=0, column=1, padx=4)
        self.proxy_var = tk.StringVar(value=self.settings.get("proxy", "127.0.0.1:1080"))
        ttk.Entry(px, textvariable=self.proxy_var, width=30).grid(row=0, column=2, padx=4)
        ttk.Label(
            px,
            text="Адрес:порт, например 127.0.0.1:1080. Если у вас включён VPN на компьютере, "
                 "прокси не нужен — программа пойдёт через VPN сама.",
            foreground="#555",
            wraplength=520,
        ).grid(row=0, column=3, padx=10, sticky="w")

        # --- таблица результатов
        mid = ttk.Frame(self.root)
        mid.pack(fill="both", expand=True, **pad)
        cols = [c[0] for c in self.COLUMNS]
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="browse")
        for key, title, width, sortable in self.COLUMNS:
            cmd = (lambda k=key: self._sort_by(k)) if sortable else ""
            self.tree.heading(key, text=title, command=cmd)
            self.tree.column(key, width=width, anchor="e" if key == "seeders" else "w",
                             stretch=(key == "name"))
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self.open_selected)
        self.tree.bind("<Return>", self.open_selected)
        self.tree.bind("<Button-3>", self._show_menu)

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Открыть в торрент-клиенте", command=self.open_selected)
        self.menu.add_command(label="Копировать ссылку", command=self.copy_link)

        # --- низ
        bottom = ttk.Frame(self.root)
        bottom.pack(fill="x", **pad)
        ttk.Button(bottom, text="Открыть в торрент-клиенте", command=self.open_selected).pack(
            side="left"
        )
        ttk.Button(bottom, text="Копировать ссылку", command=self.copy_link).pack(
            side="left", padx=6
        )
        self.status_var = tk.StringVar(value="Введите запрос и нажмите «Найти».")
        ttk.Label(bottom, textvariable=self.status_var, foreground="#333").pack(
            side="left", padx=12
        )

    def status(self, text):
        self.status_var.set(text)

    # ------------------------------------------------------------ поиск
    def start_search(self, event=None):
        if self.busy:
            return
        query = self.query_var.get().strip()
        if not query:
            return
        sources = [n for n, v in self.source_vars.items() if v.get()]
        if not sources:
            messagebox.showwarning("Нет источников", "Отметьте хотя бы один сайт для поиска.")
            return
        proxy = None
        if self.use_proxy.get():
            proxy = build_proxy(self.proxy_kind.get(), self.proxy_var.get())
            if not proxy:
                messagebox.showwarning("Прокси", "Впишите адрес прокси или снимите галочку.")
                return

        self._save()
        self.busy = True
        self.current_proxy = proxy
        self.search_btn.config(state="disabled")
        self.status("Ищу...")
        threading.Thread(target=self._worker, args=(query, proxy, sources), daemon=True).start()

    def _worker(self, query, proxy, sources):
        session = ts.make_session(proxy)
        results, errors = [], []
        with cf.ThreadPoolExecutor(max_workers=max(1, len(sources))) as ex:
            futures = {ex.submit(ts.SOURCES[n], session, query): n for n in sources}
            for fut in cf.as_completed(futures):
                name = futures[fut]
                try:
                    results.extend(fut.result())
                except Exception as e:
                    errors.append((name, f"{type(e).__name__}: {e}"))
        results = ts.dedupe(results)
        self.queue.put(("done", results, errors))

    def _on_done(self, results, errors):
        self.busy = False
        self.search_btn.config(state="normal")
        self.results = results
        self._refill()

        failed = ", ".join(n for n, _ in errors)
        text = f"Найдено: {len(results)}"
        if failed:
            text += f". Не ответили: {failed}"
        self.status(text)

        if errors and not results:
            details = "\n".join(f"{n}: {e}" for n, e in errors)
            messagebox.showwarning(
                "Источники не отвечают",
                "Ни один сайт не ответил. Проверьте интернет, включите VPN "
                "или укажите прокси.\n\n" + details,
            )

    # ------------------------------------------------------------ таблица
    def _sort_by(self, col):
        if self.sort_col == col:
            self.sort_rev = not self.sort_rev
        else:
            self.sort_col = col
            self.sort_rev = col == "seeders"
        self._refill()

    def _refill(self):
        col = self.sort_col
        if col == "seeders":
            keyf = lambda r: r["seeders"]
        else:
            keyf = lambda r: str(r[col]).lower()
        self.results.sort(key=keyf, reverse=self.sort_rev)

        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.results):
            self.tree.insert(
                "", "end", iid=str(i),
                values=(r["source"], r["name"], r["seeders"], r["size"]),
            )

        arrow = " ▼" if self.sort_rev else " ▲"
        for key, title, _, sortable in self.COLUMNS:
            self.tree.heading(key, text=title + (arrow if key == col else ""))

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            self.status("Сначала выберите раздачу в списке.")
            return None
        return self.results[int(sel[0])]

    def _show_menu(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            self.tree.selection_set(row)
            self.menu.tk_popup(event.x_root, event.y_root)

    # ------------------------------------------------------------ действия
    def copy_link(self):
        r = self._selected()
        if not r:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(r["link"])
        self.status("Ссылка скопирована в буфер обмена.")

    def open_selected(self, event=None):
        r = self._selected()
        if not r:
            return
        link = r["link"]
        if link.startswith("magnet:"):
            try:
                ts.open_link(link)
                self.status("Отправлено в торрент-клиент.")
            except Exception as e:
                messagebox.showerror(
                    "Ошибка",
                    f"Не удалось открыть ссылку: {e}\n\n"
                    "Установите торрент-клиент (например, qBittorrent).",
                )
        else:
            self.status("Скачиваю .torrent файл...")
            threading.Thread(
                target=self._download_and_open, args=(link, self.current_proxy), daemon=True
            ).start()

    def _download_and_open(self, link, proxy):
        try:
            s = ts.make_session(proxy)
            resp = s.get(link, timeout=30)
            resp.raise_for_status()
            path = os.path.join(tempfile.gettempdir(), f"ts_{abs(hash(link))}.torrent")
            with open(path, "wb") as f:
                f.write(resp.content)
            ts.open_link(path)
            self.queue.put(("status", "Отправлено в торрент-клиент."))
        except Exception as e:
            self.queue.put(("error", f"Не удалось скачать .torrent: {e}"))

    # ------------------------------------------------------------ служебное
    def _poll(self):
        try:
            while True:
                msg = self.queue.get_nowait()
                if msg[0] == "done":
                    self._on_done(msg[1], msg[2])
                elif msg[0] == "status":
                    self.status(msg[1])
                elif msg[0] == "error":
                    self.status("Ошибка.")
                    messagebox.showerror("Ошибка", msg[1])
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _save(self):
        save_settings({
            "use_proxy": self.use_proxy.get(),
            "proxy_kind": self.proxy_kind.get(),
            "proxy": self.proxy_var.get(),
            "sources": {n: v.get() for n, v in self.source_vars.items()},
        })

    def _on_close(self):
        self._save()
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
