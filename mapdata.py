"""Install a regional Shortbread extract without using any vehicle data."""

import os
from pathlib import Path
import shutil
import sqlite3
import sys
import zipfile

import requests

ROOT = Path("/maps")
SOURCES = {
    "helsinki": "https://download.bbbike.org/osm/bbbike/Helsinki/Helsinki.osm.mbtiles-shortbread.zip",
    "finland": "https://download.geofabrik.de/europe/finland/finland-shortbread-1.0.mbtiles",
}


def install(region, refresh):
    url = SOURCES[region]
    dest = ROOT / (region + ".mbtiles")
    if dest.exists() and not refresh:
        return
    archive = ROOT / (region + ".download")
    tmp = ROOT / (region + ".tmp")
    try:
        print(f"Downloading OpenStreetMap data for {region}...", flush=True)
        with requests.get(url, stream=True, timeout=(10, 90)) as response:
            response.raise_for_status()
            with archive.open("wb") as out:
                for part in response.iter_content(1024 * 512):
                    out.write(part)
        if url.endswith(".zip"):
            with zipfile.ZipFile(archive) as source:
                name = next(n for n in source.namelist() if n.endswith(".mbtiles"))
                with source.open(name) as src, tmp.open("wb") as out:
                    shutil.copyfileobj(src, out)
        else:
            archive.replace(tmp)
        db = sqlite3.connect(tmp.as_uri() + "?immutable=1", uri=True)
        try:
            meta = dict(db.execute("SELECT name, value FROM metadata"))
            if meta["format"] != "pbf" or not db.execute("SELECT 1 FROM tiles LIMIT 1").fetchone():
                raise ValueError("Invalid map data")
        finally:
            db.close()
        os.replace(tmp, dest)
    finally:
        archive.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    install(sys.argv[1], "--refresh" in sys.argv)
