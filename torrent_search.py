#!/usr/bin/env python3
"""
Мультипоиск по торрент-источникам с поддержкой прокси.

Установка (один раз, в командной строке Windows):
    pip install requests pysocks

Примеры запуска:
    python torrent_search.py ubuntu
    python torrent_search.py "debian iso" --proxy socks5h://127.0.0.1:1080
    python torrent_search.py ubuntu --proxy http://127.0.0.1:8080

Если у вас включён VPN на уровне системы (WireGuard, OpenVPN, Outline и т.п.),
программа и так пойдёт через него, --proxy тогда не нужен.
"""
import argparse
import concurrent.futures as cf
import html as htmllib
import os
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET

import requests

TIMEOUT = 15
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) torrent-search/1.0"

TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
]


def human_size(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "?"
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} ПБ"


def make_magnet(info_hash, name):
    tr = "".join("&tr=" + urllib.parse.quote(t) for t in TRACKERS)
    return f"magnet:?xt=urn:btih:{info_hash}&dn={urllib.parse.quote(name)}{tr}"


# ---------------------------------------------------------------- источники
# Каждый источник — функция (session, query) -> список словарей:
# {"source", "name", "seeders", "size", "link"}
# Чтобы добавить новый сайт, напишите такую же функцию и внесите её в SOURCES.

def search_apibay(s, q):
    r = s.get("https://apibay.org/q.php", params={"q": q}, timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for d in r.json():
        if d.get("id") == "0":  # так API сообщает «ничего не найдено»
            continue
        out.append({
            "source": "apibay",
            "name": d["name"],
            "seeders": int(d.get("seeders", 0)),
            "size": human_size(d.get("size")),
            "link": make_magnet(d["info_hash"], d["name"]),
        })
    return out


def search_nyaa(s, q):
    r = s.get("https://nyaa.si/", params={"page": "rss", "q": q, "s": "seeders", "o": "desc"},
              timeout=TIMEOUT)
    r.raise_for_status()
    ns = {"nyaa": "https://nyaa.si/xmlns/nyaa"}
    root = ET.fromstring(r.content)
    out = []
    for item in root.iter("item"):
        name = item.findtext("title", "")
        h = item.findtext("nyaa:infoHash", "", ns)
        if not h:
            continue
        out.append({
            "source": "nyaa",
            "name": name,
            "seeders": int(item.findtext("nyaa:seeders", "0", ns)),
            "size": item.findtext("nyaa:size", "?", ns),
            "link": make_magnet(h, name),
        })
    return out


def search_archive(s, q):
    """Internet Archive: легальный контент (книги, фильмы в общественном достоянии, софт и т.д.)."""
    r = s.get(
        "https://archive.org/advancedsearch.php",
        params={"q": q, "fl[]": ["identifier", "title"], "rows": 20,
                "output": "json", "sort[]": "downloads desc"},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    out = []
    for d in r.json()["response"]["docs"]:
        ident = d["identifier"]
        out.append({
            "source": "archive.org",
            "name": d.get("title", ident),
            "seeders": 0,
            "size": "?",
            "link": f"https://archive.org/download/{ident}/{ident}_archive.torrent",
        })
    return out


def get_first(s, urls, **kw):
    """Пробует зеркала сайта по очереди и возвращает первый удачный ответ."""
    last = None
    for url in urls:
        try:
            r = s.get(url, timeout=TIMEOUT, **kw)
            r.raise_for_status()
            return r
        except Exception as e:
            last = e
    raise last


def search_knaben(s, q):
    """Knaben — агрегатор: сам собирает раздачи с RuTracker, 1337x, TPB, Nyaa и др."""
    payload = {
        "search_type": "100%",
        "search_field": "title",
        "query": q,
        "order_by": "seeders",
        "order_direction": "desc",
        "size": 100,
    }
    last = None
    for url in ("https://api.knaben.org/v1", "https://api.knaben.eu/v1"):
        try:
            r = s.post(url, json=payload, timeout=TIMEOUT)
            r.raise_for_status()
            data = r.json()
            break
        except Exception as e:
            last = e
    else:
        raise last

    out = []
    for h in data.get("hits", []):
        title = h.get("title", "")
        link = h.get("magnetUrl")
        if not link and h.get("hash"):
            link = make_magnet(h["hash"], title)
        if not link:
            continue
        tracker = h.get("tracker")
        out.append({
            "source": f"knaben/{tracker}" if tracker else "knaben",
            "name": title,
            "seeders": int(h.get("seeders") or 0),
            "size": human_size(h.get("bytes")),
            "link": link,
        })
    return out


def search_torrents_csv(s, q):
    """torrents-csv — открытая база раздач (нужно минимум 3 символа в запросе)."""
    if len(q.strip()) < 3:
        return []
    r = get_first(s, ["https://torrents-csv.com/service/search"],
                  params={"q": q, "size": 100})
    data = r.json()
    if isinstance(data, dict):
        data = data.get("torrents", [])
    out = []
    for d in data:
        if not d.get("infohash"):
            continue
        out.append({
            "source": "torrents-csv",
            "name": d.get("name", ""),
            "seeders": int(d.get("seeders") or 0),
            "size": human_size(d.get("size_bytes")),
            "link": make_magnet(d["infohash"], d.get("name", "")),
        })
    return out


RUTOR_ROW = re.compile(r'<tr class="(?:gai|tum)">(.*?)</tr>', re.S)


def search_rutor(s, q):
    """Rutor — русскоязычный трекер. Страница разбирается регулярками, при смене вёрстки сайта
    этот источник может перестать находить раздачи — тогда его нужно будет поправить."""
    urls = [f"https://{d}/search/0/0/000/0/{urllib.parse.quote(q)}"
            for d in ("rutor.info", "rutor.is")]
    r = get_first(s, urls)
    r.encoding = "utf-8"
    out = []
    for row in RUTOR_ROW.findall(r.text):
        mag = re.search(r'href="(magnet:[^"]+)"', row)
        title = re.search(r'href="/torrent/\d+[^"]*">(.*?)</a>', row, re.S)
        if not mag or not title:
            continue
        size = re.search(r'([\d.,]+(?:&nbsp;|\s)+(?:TB|GB|MB|KB))', row)
        seeds = re.search(r'class="green">.*?(\d+)</span>', row, re.S)
        out.append({
            "source": "rutor",
            "name": htmllib.unescape(re.sub(r"<[^>]+>", "", title.group(1))).strip(),
            "seeders": int(seeds.group(1)) if seeds else 0,
            "size": htmllib.unescape(size.group(1)).replace("\xa0", " ") if size else "?",
            "link": htmllib.unescape(mag.group(1)),
        })
    return out


def search_yts(s, q):
    """YTS — фильмы в небольших размерах (официальный API)."""
    urls = [f"{base}/api/v2/list_movies.json"
            for base in ("https://movies-api.accel.li", "https://yts.mx")]
    r = get_first(s, urls, params={"query_term": q, "limit": 50, "sort_by": "seeds"})
    movies = (r.json().get("data") or {}).get("movies") or []
    out = []
    for m in movies:
        for t in m.get("torrents", []):
            if not t.get("hash"):
                continue
            name = f'{m.get("title_long", "")} [{t.get("quality")} {t.get("type")}]'
            out.append({
                "source": "yts",
                "name": name,
                "seeders": int(t.get("seeds") or 0),
                "size": t.get("size", "?"),
                "link": make_magnet(t["hash"], name),
            })
    return out


def dedupe(results):
    """Убирает одинаковые раздачи, найденные на нескольких сайтах (оставляет с большим числом сидов)."""
    best = {}
    for r in results:
        m = re.search(r"btih:([0-9a-zA-Z]+)", r["link"])
        key = m.group(1).lower() if m else r["link"]
        if key not in best or r["seeders"] > best[key]["seeders"]:
            best[key] = r
    return list(best.values())


SOURCES = {
    "knaben": search_knaben,
    "rutor": search_rutor,
    "apibay": search_apibay,
    "torrents-csv": search_torrents_csv,
    "yts": search_yts,
    "nyaa": search_nyaa,
    "archive": search_archive,
}


# ---------------------------------------------------------------- ядро
def make_session(proxy):
    s = requests.Session()
    s.headers["User-Agent"] = UA
    if proxy:
        s.proxies = {"http": proxy, "https": proxy}
    return s


def search_all(query, proxy):
    session = make_session(proxy)
    results, errors = [], []
    with cf.ThreadPoolExecutor(max_workers=len(SOURCES)) as ex:
        futures = {ex.submit(fn, session, query): name for name, fn in SOURCES.items()}
        for fut in cf.as_completed(futures):
            name = futures[fut]
            try:
                results.extend(fut.result())
            except Exception as e:  # один упавший сайт не должен ломать весь поиск
                errors.append(f"{name}: {type(e).__name__}: {e}")
    results = dedupe(results)
    results.sort(key=lambda r: r["seeders"], reverse=True)
    return results, errors


def open_link(link):
    """Открыть magnet/.torrent в клиенте по умолчанию (qBittorrent и т.д.)."""
    if sys.platform.startswith("win"):
        os.startfile(link)  # noqa
    elif sys.platform == "darwin":
        os.system(f'open "{link}"')
    else:
        os.system(f'xdg-open "{link}"')


def main():
    p = argparse.ArgumentParser(description="Мультипоиск торрентов")
    p.add_argument("query", help="что искать")
    p.add_argument("--proxy", help="например socks5h://127.0.0.1:1080 или http://127.0.0.1:8080")
    p.add_argument("--limit", type=int, default=30, help="сколько результатов показать")
    args = p.parse_args()

    print(f"Ищу «{args.query}» на {len(SOURCES)} источниках...")
    results, errors = search_all(args.query, args.proxy)

    for e in errors:
        print("  ! не ответил:", e, file=sys.stderr)

    if not results:
        print("Ничего не найдено. Если источники не отвечают — проверьте прокси/VPN.")
        return

    shown = results[: args.limit]
    for i, r in enumerate(shown, 1):
        print(f"{i:>3}. [{r['source']}] {r['name'][:70]}  | сиды: {r['seeders']} | {r['size']}")

    while True:
        choice = input("\nНомер раздачи для открытия в клиенте (Enter — выход): ").strip()
        if not choice:
            break
        if choice.isdigit() and 1 <= int(choice) <= len(shown):
            open_link(shown[int(choice) - 1]["link"])
            print("Отправлено в торрент-клиент.")
        else:
            print("Нет такого номера.")


if __name__ == "__main__":
    main()
