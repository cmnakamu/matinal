#!/usr/bin/env python3
"""Genera la edición diaria de El Matinal.

1. Lee los feeds RSS de fuentes.yaml (últimas 24 h o 7 días según la sección).
2. Descarta lo que ya salió en ediciones recientes y las columnas de opinión.
3. Le pide a Grok que seleccione, agrupe y resuma (con búsqueda web para
   los medios sin RSS).
4. Valida la respuesta: secciones, topes y que cada enlace venga de un feed
   o de la búsqueda.
5. Escribe docs/edicion.json y docs/archivo/AAAA-MM-DD.json.

Uso:
  python scripts/generar.py                     # edición completa (necesita XAI_API_KEY)
  python scripts/generar.py --solo-candidatos   # solo lee los feeds y muestra qué encontró
  python scripts/generar.py --candidatos c.json --respuesta r.txt --salida /tmp/x   # prueba sin API
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import yaml

RAIZ = Path(__file__).resolve().parent.parent
TZ = ZoneInfo("America/Santiago")
SECCIONES = ["chile", "mundo", "tecnologia", "producto", "fintech"]
API_URL = "https://api.x.ai/v1"


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- utilidades

def clave_url(u: str) -> str:
    """URL normalizada para comparar (sin utm, sin www, sin barra final)."""
    try:
        p = urlsplit(str(u).strip())
    except ValueError:
        return ""
    if p.scheme not in ("http", "https") or not p.netloc:
        return ""
    q = [(k, v) for k, v in parse_qsl(p.query)
         if not k.lower().startswith(("utm_", "fbclid", "gclid", "ref"))]
    host = p.netloc.lower().removeprefix("www.")
    return urlunsplit(("https", host, p.path.rstrip("/") or "/", urlencode(q), ""))


def dominio(u: str) -> str:
    try:
        return urlsplit(u).netloc.lower().removeprefix("www.")
    except ValueError:
        return ""


def texto_plano(s: str, n: int = 400) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"\s+", " ", html.unescape(s)).strip()
    return s[:n]


def leer_fecha(s) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=TZ)


# ---------------------------------------------------------------- archivo

def urls_vistas(archivo: Path, hoy: str, dias: int) -> set[str]:
    vistas: set[str] = set()
    if not archivo.exists():
        return vistas
    previas = sorted(p for p in archivo.glob("*.json") if p.stem < hoy)[-dias:]
    for p in previas:
        try:
            ed = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for n in ed.get("noticias", []):
            for f in n.get("fuentes", []):
                k = clave_url(f.get("url", ""))
                if k:
                    vistas.add(k)
    return vistas


def numero_edicion(archivo: Path, hoy: str) -> int:
    fechas = sorted(p.stem for p in archivo.glob("*.json")) if archivo.exists() else []
    if hoy in fechas:
        return fechas.index(hoy) + 1
    return len([f for f in fechas if f < hoy]) + 1


# ---------------------------------------------------------------- feeds

def leer_feeds(cfg: dict, ahora: datetime, vistas: set[str]):
    import feedparser
    import requests

    excluir_global = cfg.get("excluir_url") or []
    candidatos: dict[str, dict] = {}
    avisos: list[str] = []
    opinion = 0
    ya_leidos: dict[str, bytes] = {}

    for sec_id, sec in cfg["secciones"].items():
        desde = ahora - timedelta(hours=sec.get("ventana_horas", 24))
        for f in sec.get("feeds") or []:
            url = f["url"]
            try:
                if url not in ya_leidos:
                    r = requests.get(url, timeout=25, headers={
                        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                       "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
                        "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.8"})
                    r.raise_for_status()
                    ya_leidos[url] = r.content
                d = feedparser.parse(ya_leidos[url])
            except Exception as e:  # noqa: BLE001
                avisos.append(f"{f['medio']} no respondió")
                log(f"  ✗ {f['medio']}: {e}")
                continue
            if not d.entries:
                avisos.append(f"{f['medio']} vino vacío")
                log(f"  ✗ {f['medio']}: sin entradas")
                continue

            entradas = []
            for e in d.entries:
                link = e.get("link") or ""
                k = clave_url(link)
                if not k:
                    continue
                t = e.get("published_parsed") or e.get("updated_parsed")
                if not t:
                    continue
                pub = datetime(*t[:6], tzinfo=timezone.utc)
                if pub < desde or pub > ahora + timedelta(hours=2):
                    continue
                if any(x in link for x in excluir_global + (f.get("excluir_url") or [])):
                    opinion += 1
                    continue
                if k in vistas:
                    continue
                entradas.append((pub, e, link, k))

            entradas.sort(key=lambda x: x[0], reverse=True)
            tope = f.get("max", sec.get("max_por_feed", 15))
            for pub, e, link, k in entradas[:tope]:
                cid = "c" + hashlib.sha1(k.encode()).hexdigest()[:10]
                candidatos.setdefault(cid, {
                    "id": cid,
                    "seccion": sec_id,
                    "medio": f["medio"],
                    "titulo": texto_plano(e.get("title", ""), 220),
                    "link": link,
                    "publicado": pub.astimezone(TZ).isoformat(timespec="seconds"),
                    "extracto": texto_plano(e.get("summary", "")),
                })
            log(f"  ✓ {f['medio']}: {min(len(entradas), tope)} nuevas")

    return list(candidatos.values()), avisos, opinion


# ---------------------------------------------------------------- Grok

def herramientas(cfg: dict, ahora: datetime) -> list[dict]:
    tools = []
    web = cfg.get("busqueda_web") or {}
    if web.get("activa", True):
        t = {"type": "web_search"}
        dom = [d.removeprefix("www.") for d in (web.get("dominios") or [])][:5]
        if dom:
            t["filters"] = {"allowed_domains": dom}
        tools.append(t)
    x = cfg.get("busqueda_x") or {}
    if x.get("activa"):
        t = {
            "type": "x_search",
            "from_date": (ahora - timedelta(days=1)).date().isoformat(),
            "to_date": (ahora + timedelta(days=1)).date().isoformat(),
        }
        cuentas = [c.lstrip("@") for c in (x.get("cuentas") or [])][:20]
        if cuentas:
            t["allowed_x_handles"] = cuentas
        tools.append(t)
    return tools


def pedir_a_grok(cfg: dict, prompt: str, entrada: dict, ahora: datetime, nota: str = ""):
    from openai import OpenAI

    client = OpenAI(api_key=os.environ["XAI_API_KEY"], base_url=API_URL, timeout=900)
    contenido = json.dumps(entrada, ensure_ascii=False)
    if nota:
        contenido += "\n\n" + nota
    kwargs = {
        "model": cfg.get("modelo", "grok-4.7"),
        "input": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": contenido},
        ],
        "extra_body": {"max_turns": int(cfg.get("max_turnos", 6))},
    }
    tools = herramientas(cfg, ahora)
    if tools:
        kwargs["tools"] = tools
    resp = client.responses.create(**kwargs)

    citas: set[str] = set()
    for item in getattr(resp, "output", None) or []:
        for c in getattr(item, "content", None) or []:
            for a in getattr(c, "annotations", None) or []:
                u = getattr(a, "url", None)
                if u:
                    citas.add(u)
    extra = getattr(resp, "model_extra", None) or {}
    for u in extra.get("citations") or []:
        if isinstance(u, str):
            citas.add(u)
        elif isinstance(u, dict) and u.get("url"):
            citas.add(u["url"])
    uso = getattr(resp, "usage", None)
    if uso:
        log(f"  tokens: entrada {getattr(uso, 'input_tokens', '?')}, salida {getattr(uso, 'output_tokens', '?')}")
    return resp.output_text or "", citas


def extraer_json(texto: str) -> dict:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", texto, re.S)
    if m:
        texto = m.group(1)
    i, j = texto.find("{"), texto.rfind("}")
    if i < 0 or j < i:
        raise ValueError("la respuesta no trae un objeto JSON")
    return json.loads(texto[i:j + 1])


# ---------------------------------------------------------------- validación

def validar(bruto: dict, candidatos: list[dict], citas: set[str], cfg: dict,
            ahora: datetime) -> tuple[list[dict], int]:
    if not isinstance(bruto, dict) or not isinstance(bruto.get("noticias"), list):
        raise ValueError("falta la lista 'noticias'")

    por_url = {clave_url(c["link"]): c for c in candidatos}
    citas_ok = {clave_url(u) for u in citas}
    web_ok = {d.removeprefix("www.") for d in ((cfg.get("busqueda_web") or {}).get("dominios") or [])}

    def fuente_valida(url: str) -> bool:
        k = clave_url(url)
        if not k:
            return False
        if k in por_url or k in citas_ok:
            return True
        d = dominio(url)
        return any(d == w or d.endswith("." + w) for w in web_ok)

    cuenta = {s: 0 for s in SECCIONES}
    ids: set[str] = set()
    salida: list[dict] = []

    for n in bruto["noticias"]:
        if not isinstance(n, dict):
            continue
        sec = n.get("seccion")
        if sec not in cfg["secciones"]:
            continue
        if cuenta[sec] >= cfg["secciones"][sec].get("max_noticias", 6):
            continue
        titular = " ".join(str(n.get("titular", "")).split())[:180]
        resumen = " ".join(str(n.get("resumen", "")).split())[:420]
        if not titular or not resumen:
            continue

        fuentes, vistos = [], set()
        for f in n.get("fuentes") or []:
            if not isinstance(f, dict):
                continue
            url = str(f.get("url", "")).strip()
            k = clave_url(url)
            if k in vistos or not fuente_valida(url):
                if k and k not in vistos:
                    log(f"  ! enlace descartado (no viene de un feed ni de la búsqueda): {url}")
                continue
            vistos.add(k)
            cand = por_url.get(k) or {}
            fuentes.append({
                "medio": str(f.get("medio") or cand.get("medio") or dominio(url))[:60],
                "nota": str(f.get("nota") or "")[:50],
                "url": url,
            })
        if not fuentes:
            log(f"  ! noticia descartada sin fuentes válidas: {titular}")
            continue

        fechas = [leer_fecha(por_url[clave_url(f["url"])]["publicado"])
                  for f in fuentes if clave_url(f["url"]) in por_url]
        pub = leer_fecha(n.get("publicado")) or (max(fechas) if fechas else None) or ahora
        if pub > ahora + timedelta(hours=2):
            pub = ahora

        base = re.sub(r"[^a-z0-9-]+", "-", str(n.get("id", "")).lower()).strip("-")[:40]
        nid = base or "n-" + hashlib.sha1(titular.encode()).hexdigest()[:8]
        i = 2
        while nid in ids:
            nid, i = f"{base}-{i}", i + 1
        ids.add(nid)

        try:
            dest = int(n.get("destacada") or 0)
        except (TypeError, ValueError):
            dest = 0

        salida.append({
            "id": nid,
            "seccion": sec,
            "titular": titular,
            "resumen": resumen,
            "publicado": pub.astimezone(TZ).isoformat(timespec="seconds"),
            "destacada": dest if 1 <= dest <= 3 else 0,
            "tipo": "analisis" if n.get("tipo") == "analisis" else "hecho",
            "fuentes": fuentes,
        })
        cuenta[sec] += 1

    # Deja exactamente una 1, una 2 y una 3 (si hay).
    dest = sorted((x for x in salida if x["destacada"]), key=lambda x: x["destacada"])
    for x in salida:
        x["destacada"] = 0
    for orden, x in enumerate(dest[:3], start=1):
        x["destacada"] = orden

    try:
        opinion = int((bruto.get("excluidas") or {}).get("opinion") or 0)
    except (TypeError, ValueError):
        opinion = 0
    return salida, max(opinion, 0)


# ---------------------------------------------------------------- principal

def main() -> int:
    ap = argparse.ArgumentParser(description="Genera la edición diaria de El Matinal")
    ap.add_argument("--solo-candidatos", action="store_true",
                    help="lee los feeds y muestra los candidatos, sin llamar a Grok")
    ap.add_argument("--candidatos", help="usar un JSON de candidatos en vez de leer los feeds")
    ap.add_argument("--respuesta", help="usar un archivo como respuesta de Grok (pruebas)")
    ap.add_argument("--salida", default=str(RAIZ / "docs"), help="carpeta de salida")
    ap.add_argument("--fecha", help="forzar la fecha de la edición (AAAA-MM-DD)")
    ap.add_argument("--si-falta", action="store_true",
                    help="no hace nada si la edición de hoy ya existe (para los horarios de respaldo)")
    a = ap.parse_args()

    cfg = yaml.safe_load((RAIZ / "fuentes.yaml").read_text(encoding="utf-8"))
    ahora = datetime.now(TZ)
    if a.fecha:
        ahora = datetime.fromisoformat(a.fecha).replace(hour=7, tzinfo=TZ)
    hoy = ahora.date().isoformat()
    salida = Path(a.salida)
    archivo = salida / "archivo"

    log(f"El Matinal · {hoy}")
    if a.si_falta and (archivo / f"{hoy}.json").exists():
        log("La edición de hoy ya existe: no se genera otra.")
        return 0
    vistas = urls_vistas(archivo, hoy, int(cfg.get("dias_sin_repetir", 7)))

    if a.candidatos:
        candidatos = json.loads(Path(a.candidatos).read_text(encoding="utf-8"))
        avisos, opinion_feeds = [], 0
    else:
        log("Leyendo feeds…")
        candidatos, avisos, opinion_feeds = leer_feeds(cfg, ahora, vistas)
    log(f"{len(candidatos)} candidatos")

    if a.solo_candidatos:
        print(json.dumps({"avisos": avisos, "candidatos": candidatos}, ensure_ascii=False, indent=1))
        return 0
    if not candidatos:
        log("No hay candidatos: se mantiene la edición anterior.")
        return 1

    entrada = {
        "fecha": hoy,
        "secciones": {
            k: {
                "nombre": v.get("nombre", k),
                "max_noticias": v.get("max_noticias", 6),
                "frecuencia": "semanal" if v.get("ventana_horas", 24) > 48 else "diaria",
            } for k, v in cfg["secciones"].items()
        },
        "sitios_sin_rss": (cfg.get("busqueda_web") or {}).get("dominios") or [],
        "candidatos": candidatos,
    }
    prompt = (RAIZ / "prompt.md").read_text(encoding="utf-8")

    bruto, citas, error = None, set(), None
    intentos = 1 if a.respuesta else 2
    for intento in range(intentos):
        if a.respuesta:
            texto = Path(a.respuesta).read_text(encoding="utf-8")
        else:
            if not os.environ.get("XAI_API_KEY"):
                log("Falta la variable XAI_API_KEY.")
                return 2
            log(f"Pidiendo la edición a Grok (intento {intento + 1})…")
            nota = "" if intento == 0 else (
                f"Tu respuesta anterior no se pudo leer ({error}). Devuelve solo el objeto JSON.")
            texto, nuevas = pedir_a_grok(cfg, prompt, entrada, ahora, nota)
            citas |= nuevas
        try:
            bruto = extraer_json(texto)
            noticias, opinion = validar(bruto, candidatos, citas, cfg, ahora)
            if not noticias:
                raise ValueError("ninguna noticia pasó la validación")
            break
        except (ValueError, json.JSONDecodeError) as e:
            error = str(e)
            log(f"  ✗ respuesta inválida: {e}")
            bruto = None
    if bruto is None:
        log("No se pudo generar la edición: se mantiene la anterior.")
        return 1

    edicion = {
        "fecha": hoy,
        "edicion": numero_edicion(archivo, hoy),
        "generado": datetime.now(TZ).isoformat(timespec="seconds"),
        "excluidas": {"opinion": opinion + opinion_feeds},
        "avisos": avisos,
        "noticias": noticias,
    }
    archivo.mkdir(parents=True, exist_ok=True)
    datos = json.dumps(edicion, ensure_ascii=False, indent=1)
    (salida / "edicion.json").write_text(datos, encoding="utf-8")
    (archivo / f"{hoy}.json").write_text(datos, encoding="utf-8")

    por_sec = {s: sum(1 for n in noticias if n["seccion"] == s) for s in SECCIONES}
    log("Listo: " + ", ".join(f"{s} {c}" for s, c in por_sec.items() if c))
    return 0


if __name__ == "__main__":
    sys.exit(main())
