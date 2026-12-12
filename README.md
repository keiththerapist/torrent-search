# Torrent Search

Мультипоиск по торрент-источникам с графическим интерфейсом на tkinter и поддержкой прокси.
Работает на Windows, Linux и macOS (нужен только Python).

## Возможности

- Поиск одновременно по нескольким источникам (Knaben, Rutor, Pirate Bay, torrents-csv, YTS, Nyaa, Internet Archive).
- Графический интерфейс (`torrent_gui.py`) и консольный режим (`torrent_search.py`).
- Поддержка SOCKS5/HTTP-прокси (например, для Tor или VPN).
- Сортировка результатов по размеру и раздачам, открытие страницы торрента.
- Настройки источников и прокси сохраняются в `settings.json`.

## Установка

```bash
pip install requests pysocks
```

## Запуск

```bash
# графический интерфейс
start.bat          # Windows: сам установит зависимости
# или
python torrent_gui.py
```

```bash
# консоль
python torrent_search.py ubuntu
python torrent_search.py "debian iso" --proxy socks5h://127.0.0.1:1080
python torrent_search.py ubuntu --proxy http://127.0.0.1:8080
```

Если включён системный VPN (WireGuard, OpenVPN, Outline и т. п.), прокси указывать не нужно.

## Настройка

Скопируй `settings.example.json` в `settings.json` и поправь под себя:

```json
{
  "use_proxy": true,
  "proxy_kind": "SOCKS5",
  "proxy": "127.0.0.1:1080",
  "sources": { "knaben": true, "rutor": true, "apibay": true }
}
```

`settings.json` не попадает в репозиторий (личные настройки).

## Требования

- Python 3.9+
- `requests`, `pysocks`
- tkinter (входит в стандартную поставку Python для Windows)

---

Программа только ищет торренты в публичных каталогах и не скачивает контент.

Если проект оказался полезным, можно поддержать автора на [Boosty](https://boosty.to/keiththerapist).
