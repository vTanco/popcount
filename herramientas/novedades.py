#!/usr/bin/env python3
"""Novedades del catálogo de Popcount: estrenos recientes de TMDB, con sus notas al día.

Las apps llevan dentro un catálogo fijo (el de la fecha BASE). Cada día, este script genera
catalogo/novedades.json con las películas estrenadas desde un año antes de BASE hasta hoy
que tengan al menos MIN_VOTES votos (menos que los 40 del catálogo, para que los estrenos
aparezcan antes). Las apps lo descargan al abrirse y lo juntan con su catálogo:
añaden las que no tienen y actualizan nota y votos de las que ya tienen.

Uso:  python3 herramientas/novedades.py --out _site/catalogo/novedades.json
Token de TMDB (v4 o clave v3): variable TMDB_TOKEN o ~/.config/popcount/tmdb_token. Nunca se imprime.
Cuando las apps salgan con un catálogo nuevo, cambia BASE (y la fecha del catálogo en las apps).
"""
import argparse, datetime, json, os, pathlib, sys, threading, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = datetime.date(2026, 12, 14)      # fecha del catálogo que llevan las apps
MIN_VOTES = 15
API = "https://api.themoviedb.org/3"
GENRES = {28: "Action", 12: "Adventure", 16: "Animation", 35: "Comedy", 80: "Crime", 99: "Documentary",
          18: "Drama", 10751: "Family", 14: "Fantasy", 36: "History", 27: "Horror", 10402: "Music",
          9648: "Mystery", 10749: "Romance", 878: "Sci-Fi", 10770: "TV Movie", 53: "Thriller",
          10752: "War", 37: "Western"}


def token():
    t = os.environ.get("TMDB_TOKEN")
    if not t:
        f = pathlib.Path.home() / ".config/popcount/tmdb_token"
        if f.exists():
            t = "".join(f.read_text().split())
    if not t:
        sys.exit("Falta el token de TMDB (TMDB_TOKEN)")
    return t.strip()


class Client:
    """GET con límite de ritmo (TMDB admite ~50 peticiones/s) y reintentos."""
    def __init__(self, tok, rate=30):
        self.tok, self.gap, self.lock, self.next = tok, 1.0 / rate, threading.Lock(), 0.0

    def get(self, path, **params):
        short = len(self.tok) == 32 and not self.tok.startswith("eyJ")
        if short:
            params = {**params, "api_key": self.tok}
        url = f"{API}{path}?{urllib.parse.urlencode(params)}"
        for attempt in range(6):
            with self.lock:
                now = time.monotonic(); wait = self.next - now
                self.next = max(now, self.next) + self.gap
            if wait > 0:
                time.sleep(wait)
            headers = {"Accept": "application/json", "User-Agent": "Popcount-catalog/1.0"}
            if not short:
                headers["Authorization"] = f"Bearer {self.tok}"
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                if e.code == 401:
                    sys.exit("TMDB rechaza el token (401)")
                time.sleep(2 ** attempt if e.code != 429 else 5)
            except Exception:
                time.sleep(2 ** attempt)
        raise RuntimeError(f"TMDB no responde: {path}")


def recent_ids(c, since, until):
    q = {"primary_release_date.gte": since, "primary_release_date.lte": until, "vote_count.gte": MIN_VOTES,
         "sort_by": "vote_count.desc", "include_adult": "false", "include_video": "false"}
    first = c.get("/discover/movie", **q) or {}
    ids = [m["id"] for m in first.get("results", [])]
    for p in range(2, min(first.get("total_pages", 1), 500) + 1):
        ids += [m["id"] for m in (c.get("/discover/movie", page=p, **q) or {}).get("results", [])]
    return list(dict.fromkeys(ids))


def details(c, mid):
    """Igual que build_tmdb_catalog.py de las apps: mismo formato de película."""
    d = c.get(f"/movie/{mid}", language="es-ES", append_to_response="credits,translations")
    if not d or d.get("adult") or d.get("video"):
        return None
    rd = d.get("release_date") or ""
    if len(rd) < 4:
        return None
    if rd > datetime.date.today().isoformat() or d.get("status") not in (None, "Released"):
        return None
    runtime = d.get("runtime") or None
    if runtime is not None and runtime < 40:
        return None
    tr = {(t.get("iso_639_1"), t.get("iso_3166_1")): (t.get("data") or {}).get("title") or ""
          for t in (d.get("translations") or {}).get("translations", [])}
    original = d.get("original_title") or d.get("title") or ""
    en = tr.get(("en", "US")) or tr.get(("en", "GB")) or ""
    es = tr.get(("es", "ES")) or ""
    if d.get("original_language") == "en" and not en:
        en = original
    if d.get("original_language") == "es" and not es:
        es = original
    imdb = d.get("imdb_id") or ""
    m = {
        "id": imdb if imdb.startswith("tt") else f"tmdb:{d['id']}",
        "title": en or original,
        "original": original,
        "year": int(rd[:4]),
        "genres": [GENRES[g["id"]] for g in d.get("genres", []) if g["id"] in GENRES],
        "rating": round(float(d.get("vote_average") or 0), 1),
        "votes": int(d.get("vote_count") or 0),
        "directors": [p["name"] for p in (d.get("credits") or {}).get("crew", []) if p.get("job") == "Director"][:3],
        "tmdb": str(d["id"]),
    }
    if es:
        m["spanish"] = es
    if runtime:
        m["runtime"] = runtime
    if d.get("poster_path"):
        m["poster"] = d["poster_path"]
        en = (c.get(f"/movie/{mid}", language="en-US") or {}).get("poster_path")
        if en and en != m["poster"]:
            m["poster_en"] = en          # póster en inglés, si es distinto del de España
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    c = Client(token())
    today = datetime.date.today()
    ids = recent_ids(c, (BASE - datetime.timedelta(days=365)).isoformat(), today.isoformat())
    print(f"{len(ids)} estrenos recientes con ≥{MIN_VOTES} votos")
    with ThreadPoolExecutor(8) as pool:
        movies = [m for m in pool.map(lambda i: details(c, i), ids) if m]
    best = {}
    for m in movies:
        if m["id"] not in best or m["votes"] > best[m["id"]]["votes"]:
            best[m["id"]] = m
    movies = sorted(best.values(), key=lambda m: -m["votes"])
    if len(movies) < 50:
        sys.exit(f"Solo {len(movies)} películas: algo va mal con TMDB; no se publica")
    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        if json.loads(out.read_text()).get("movies") == movies:
            print("sin cambios respecto a lo publicado")
            return
    except Exception:
        pass
    payload = {"version": 1, "base": BASE.isoformat(),
               "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "movies": movies}
    out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    print(f"escrito {out} ({out.stat().st_size / 1e3:.0f} KB, {len(movies)} películas)")


if __name__ == "__main__":
    main()
