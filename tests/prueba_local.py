"""Prueba sin internet ni API: feeds simulados + respuesta simulada de Grok.

Uso: python tests/prueba_local.py
"""
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import generar  # noqa: E402

TZ = ZoneInfo("America/Santiago")
ahora = datetime.now(TZ)


def rss(items):
    cuerpo = "".join(
        f"<item><title>{t}</title><link>{l}</link>"
        f"<pubDate>{(ahora - timedelta(hours=h)).strftime('%a, %d %b %Y %H:%M:%S %z')}</pubDate>"
        f"<description>{d}</description></item>" for t, l, h, d in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{cuerpo}</channel></rss>'.encode()


FEEDS = {
    "https://chile.test/feed": rss([
        ("Plantas de agua detenidas", "https://chile.test/agua?utm_source=rss", 2, "Seis de ocho plantas."),
        ("Columna: el país que queremos", "https://chile.test/opinion/columna", 3, "Opinión."),
        ("Noticia vieja", "https://chile.test/vieja", 60, "Fuera de ventana."),
        ("Ya publicada ayer", "https://chile.test/repetida", 5, "Repetida."),
    ]),
    "https://pm.test/feed": rss([("Ensayo de producto", "https://pm.test/p/ensayo", 72, "Semanal.")]),
}


class Resp:
    def __init__(self, c):
        self.content = c

    def raise_for_status(self):
        if self.content is None:
            raise RuntimeError("404")


def falso_get(url, **_):
    return Resp(FEEDS.get(url))


def main():
    import requests
    requests.get = falso_get
    cfg = {
        "excluir_url": ["/opinion/"],
        "busqueda_web": {"dominios": ["biobiochile.cl"]},
        "secciones": {
            "chile": {"ventana_horas": 24, "max_noticias": 9, "feeds": [
                {"medio": "Chile Test", "url": "https://chile.test/feed"},
                {"medio": "Caído", "url": "https://caido.test/feed"}]},
            "producto": {"ventana_horas": 168, "max_noticias": 5, "feeds": [
                {"medio": "PM Test", "url": "https://pm.test/feed"}]},
        },
    }
    vistas = {generar.clave_url("https://chile.test/repetida")}
    cands, avisos, opinion = generar.leer_feeds(cfg, ahora, vistas)
    titulos = sorted(c["titulo"] for c in cands)
    assert titulos == ["Ensayo de producto", "Plantas de agua detenidas"], titulos
    assert opinion == 1 and avisos == ["Caído no respondió"], (opinion, avisos)
    print("✓ feeds: ventana, opinión, repetidas y feed caído")

    agua = next(c for c in cands if "agua" in c["link"])
    respuesta = {
        "excluidas": {"opinion": 2},
        "noticias": [
            {"id": "Agua Santiago!", "seccion": "chile", "titular": "Seis plantas detenidas",
             "resumen": "Resumen.", "destacada": 2, "tipo": "hecho",
             "fuentes": [{"medio": "Chile Test", "url": "https://chile.test/agua"},
                         {"medio": "Inventado", "url": "https://inventado.test/nota"},
                         {"medio": "BioBio", "url": "https://www.biobiochile.cl/noticias/x"}]},
            {"id": "inventada", "seccion": "chile", "titular": "Sin fuente real", "resumen": "x",
             "destacada": 1, "fuentes": [{"medio": "X", "url": "https://falso.test/a"}]},
            {"id": "ensayo", "seccion": "producto", "titular": "Ensayo", "resumen": "x",
             "destacada": 2, "tipo": "analisis",
             "fuentes": [{"medio": "PM Test", "url": "https://pm.test/p/ensayo/"}]},
            {"id": "x", "seccion": "deportes", "titular": "t", "resumen": "r",
             "fuentes": [{"url": "https://chile.test/agua"}]},
        ],
    }
    noticias, op = generar.validar(respuesta, cands, set(), {**cfg}, ahora)
    assert [n["id"] for n in noticias] == ["agua-santiago", "ensayo"], noticias
    assert [f["medio"] for f in noticias[0]["fuentes"]] == ["Chile Test", "BioBio"]
    assert [n["destacada"] for n in noticias] == [1, 2] and op == 2
    assert noticias[0]["publicado"] == agua["publicado"]
    print("✓ validación: enlaces inventados fuera, secciones, ids y destacadas")

    # Corrida completa del script con archivos de prueba.
    with tempfile.TemporaryDirectory() as tmp:
        c = Path(tmp, "c.json")
        r = Path(tmp, "r.txt")
        c.write_text(json.dumps(cands), encoding="utf-8")
        r.write_text("Aquí va:\n```json\n" + json.dumps(respuesta) + "\n```", encoding="utf-8")
        out = Path(tmp, "docs")
        p = subprocess.run([sys.executable, str(RAIZ / "scripts/generar.py"), "--candidatos", str(c),
                            "--respuesta", str(r), "--salida", str(out)], capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
        ed = json.loads((out / "edicion.json").read_text(encoding="utf-8"))
        assert ed["edicion"] == 1 and len(ed["noticias"]) == 2
        assert (out / "archivo" / f"{ed['fecha']}.json").exists()
    print("✓ script completo: escribe edicion.json y el archivo del día")


if __name__ == "__main__":
    main()
