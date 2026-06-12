#!/usr/bin/env python3
"""
update_channels.py — Renueva los tokens HLS de mywebtv.cloud scrapeando Chatytv.

Modos de operación:
  1. Local  (desarrollo):  lee channels_default.json local → actualiza → guarda
  2. CI/Gist (GitHub Actions): descarga JSON del Gist → actualiza → sube de vuelta

Uso:
    # Local, solo actualiza el archivo:
    python update_channels.py

    # Local + sube al Gist:
    python update_channels.py --push-gist

    # CI: lee del Gist y sube de vuelta (usa variables de entorno):
    python update_channels.py --from-gist --push-gist

Variables de entorno:
    GIST_TOKEN   Personal Access Token de GitHub (scope: gist)
    GIST_ID      ID del Gist (parte hex de la URL, ej: dd6114ffa51fd10eefc5a4f14fa94252)

Dependencias:
    pip install requests beautifulsoup4
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------

SCRIPT_DIR = Path(__file__).parent
# Ruta al JSON local (cuando se ejecuta desde el proyecto Android)
LOCAL_JSON_PATH = SCRIPT_DIR.parent / "app" / "src" / "main" / "assets" / "channels_default.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-CO,es;q=0.9,en;q=0.8",
}

# Captura URLs del tipo: https://w1327.mywebtv.cloud/hls/<canal>/index.m3u8?token=X&expires=Y
MYWEBTV_RE = re.compile(
    r"https://[^\s\"'\\]+mywebtv\.cloud/hls/[^/\s\"'\\]+/index\.m3u8[^\s\"'\\]*"
)

REQUEST_TIMEOUT = 20   # segundos por request de scraping
DELAY_BETWEEN  = 2     # segundos entre páginas (no sobrecargar el servidor)


# ---------------------------------------------------------------------------
# GitHub Gist
# ---------------------------------------------------------------------------

def _gist_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def fetch_json_from_gist(gist_id: str, token: str) -> tuple[dict, str]:
    """
    Descarga el JSON del Gist.
    Devuelve (data_dict, nombre_del_archivo) para poder actualizar el mismo archivo.
    """
    resp = requests.get(
        f"https://api.github.com/gists/{gist_id}",
        headers=_gist_headers(token),
        timeout=15,
    )
    resp.raise_for_status()
    files: dict = resp.json().get("files", {})
    if not files:
        raise ValueError("El Gist no tiene archivos")

    # Usar el primer archivo del Gist
    filename, file_info = next(iter(files.items()))
    content = file_info.get("content") or ""
    if not content.strip():
        raise ValueError(f"El archivo '{filename}' del Gist está vacío")

    return json.loads(content), filename


def push_to_gist(json_content: str, filename: str) -> bool:
    """Actualiza el archivo `filename` del Gist con el nuevo contenido."""
    token = os.environ.get("GIST_TOKEN") or os.environ.get("gits_token")
    gist_id = os.environ.get("GIST_ID") or os.environ.get("gits_id")

    if not token or not gist_id:
        print("\n⚠  GIST_TOKEN/gits_token o GIST_ID/gits_id no configurados — omitiendo subida.")
        return False

    resp = requests.patch(
        f"https://api.github.com/gists/{gist_id}",
        json={"files": {filename: {"content": json_content}}},
        headers=_gist_headers(token),
        timeout=15,
    )
    resp.raise_for_status()
    gist_url = resp.json().get("html_url", f"https://gist.github.com/{gist_id}")
    print(f"\n✅ Gist actualizado: {gist_url}")
    # Mostrar la URL raw sin commit hash (la que debe usar la app)
    raw_url = f"https://gist.githubusercontent.com/{resp.json().get('owner', {}).get('login', 'user')}/{gist_id}/raw/{filename}"
    print(f"   URL para la app:   {raw_url}")
    return True


# ---------------------------------------------------------------------------
# Scraping
# ---------------------------------------------------------------------------

def fetch_fresh_stream_url(scrape_url: str, channel_name: str) -> str | None:
    """Descarga la página Chatytv y extrae la primera URL HLS de mywebtv.cloud."""
    try:
        resp = requests.get(scrape_url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"  ✗ Error al cargar {scrape_url}: {e}")
        return None

    # Buscar en el HTML/JS completo
    matches = MYWEBTV_RE.findall(resp.text)
    if matches:
        url = matches[0].replace("\\/", "/")  # limpiar escapes JS
        print(f"  ✓ {channel_name}: …{url[-60:]}")
        return url

    # Fallback: buscar en atributos src de iframes/video
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup.find_all(["iframe", "source", "video"], src=True):
        src = tag.get("src", "")
        if "mywebtv.cloud" in src:
            print(f"  ✓ {channel_name} (iframe): …{src[-60:]}")
            return src

    print(f"  ✗ {channel_name}: no se encontró URL en {scrape_url}")
    return None


# ---------------------------------------------------------------------------
# Lógica de actualización
# ---------------------------------------------------------------------------

def update_channels(data: dict) -> tuple[dict, int]:
    """
    Renueva los streamUrl de los canales HLS de mywebtv.cloud.
    Devuelve (data_actualizado, cantidad_actualizados).
    """
    updated = 0
    for channel in data.get("channels", []):
        stream_url: str = channel.get("streamUrl", "")
        launch_url: str = channel.get("launchUrl", "")

        if (
            channel.get("type") == "hls"
            and "mywebtv.cloud" in stream_url
            and launch_url.startswith("http")
        ):
            name = channel.get("name", channel.get("id", "?"))
            print(f"\n→ {name}")
            time.sleep(DELAY_BETWEEN)

            fresh = fetch_fresh_stream_url(launch_url, name)
            if fresh:
                channel["streamUrl"] = fresh
                updated += 1

    data["generatedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["version"] = data.get("version", 1) + 1
    return data, updated


# ---------------------------------------------------------------------------
# Punto de entrada
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Renueva tokens HLS en channels_default.json")
    parser.add_argument("--push-gist", action="store_true",
                        help="Sube el resultado al GitHub Gist tras actualizar")
    parser.add_argument("--from-gist", action="store_true",
                        help="Lee el JSON actual desde el Gist (modo CI, no necesita archivo local)")
    parser.add_argument("--json", type=Path, default=LOCAL_JSON_PATH,
                        help=f"Ruta al JSON local (por defecto: {LOCAL_JSON_PATH})")
    args = parser.parse_args()

    gist_token = os.environ.get("GIST_TOKEN") or os.environ.get("gits_token")
    gist_id    = os.environ.get("GIST_ID")    or os.environ.get("gits_id")

    gist_filename = "gistfile1.txt"  # nombre por defecto si el Gist se creó sin nombre

    # — Leer JSON —
    if args.from_gist:
        if not gist_token or not gist_id:
            print("✗ --from-gist requiere GIST_TOKEN y GIST_ID configurados", file=sys.stderr)
            sys.exit(1)
        print(f"Descargando JSON del Gist {gist_id}…")
        try:
            data, gist_filename = fetch_json_from_gist(gist_id, gist_token)
        except Exception as e:
            print(f"✗ No se pudo leer del Gist: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        json_path: Path = args.json
        if not json_path.exists():
            print(f"✗ No se encontró: {json_path}", file=sys.stderr)
            sys.exit(1)
        print(f"Leyendo {json_path}…")
        with json_path.open("r", encoding="utf-8") as f:
            data = json.load(f)

    # — Actualizar tokens —
    print(f"\nActualizando tokens (versión {data.get('version', '?')})…")
    data, updated_count = update_channels(data)
    json_content = json.dumps(data, ensure_ascii=False, indent=2)
    print(f"\n✅ {updated_count} canal(es) actualizados (nueva versión: {data['version']})")

    # — Guardar localmente (modo local) —
    if not args.from_gist:
        json_path = args.json
        with json_path.open("w", encoding="utf-8") as f:
            f.write(json_content)
        print(f"   Guardado en: {json_path}")

    # — Subir al Gist —
    if args.push_gist:
        push_to_gist(json_content, gist_filename)


if __name__ == "__main__":
    main()
