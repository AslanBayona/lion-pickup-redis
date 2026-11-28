"""Respaldo y restauracion de ambas bases.

    python respaldo.py                       # respalda PostgreSQL y Redis
    python respaldo.py postgres | redis      # solo una
    python respaldo.py listar
    python respaldo.py restaurar-redis    respaldos/redis/lpu_20261128_150000.json.gz
    python respaldo.py restaurar-postgres respaldos/postgres/lionpickup_20261128_150000.dump

PostgreSQL: pg_dump formato custom (-Fc, comprimido) con el usuario de solo
lectura lpu_lectura; se valida con pg_restore --list. Restaurar usa
PG_ADMIN_DSN (o PG_RESTORE_DSN) con --clean --if-exists.

Redis: export logico del namespace lpu:* (SCAN + lectura por tipo + PTTL) a
JSON comprimido; se restaura con un pipeline MULTI/EXEC que respeta el TTL
restante. Complementa los respaldos administrados de Redis Cloud (ver
DISENO.md), que son la copia oficial de la instancia completa.

Se conservan los ultimos BACKUP_RETENTION respaldos de cada base.
Programar en Windows (diario 02:00):
    schtasks /Create /SC DAILY /ST 02:00 /TN LionPickUpRespaldo ^
      /TR "\"C:\\ruta\\venv\\Scripts\\python.exe\" \"C:\\ruta\\respaldo.py\""
"""

import gzip
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import redis
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app import config, keys

RAIZ = Path(config.BACKUP_DIR)


def _sello() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _rotar(carpeta: Path, patron: str) -> None:
    for viejo in sorted(carpeta.glob(patron))[: -config.BACKUP_RETENTION or None]:
        viejo.unlink()


def _bin(nombre: str) -> str:
    ruta = shutil.which(nombre, path=config.PG_BIN or None) or shutil.which(nombre)
    if not ruta:
        raise SystemExit(f"No se encontro {nombre}. Define PG_BIN con la carpeta bin de PostgreSQL.")
    return ruta


def _pg_args(dsn: str) -> tuple[str, dict]:
    """Saca la contrasena de la cadena: viaja en PGPASSWORD, no en la linea de comandos."""
    partes = conninfo_to_dict(dsn)
    entorno = dict(os.environ)
    if "password" in partes:
        entorno["PGPASSWORD"] = partes.pop("password")
    return make_conninfo(**partes), entorno


# --- PostgreSQL ----------------------------------------------------------------

def respaldar_postgres() -> Path:
    dsn = config.PG_LECTURA_DSN or config.PG_ADMIN_DSN
    if not dsn:
        raise SystemExit("Define PG_LECTURA_DSN en .env")
    carpeta = RAIZ / "postgres"
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / f"lionpickup_{_sello()}.dump"
    conninfo, entorno = _pg_args(dsn)
    subprocess.run(
        [_bin("pg_dump"), "--format=custom", "--schema=lpu", "--no-owner",
         "--no-privileges", f"--file={destino}", f"--dbname={conninfo}"],
        check=True, env=entorno,
    )
    # Validacion: el archivo se puede leer y lista los objetos respaldados.
    listado = subprocess.run([_bin("pg_restore"), "--list", str(destino)],
                             check=True, capture_output=True, text=True).stdout
    tablas = sum(1 for l in listado.splitlines() if " TABLE DATA " in l)
    print(f"PostgreSQL -> {destino} ({destino.stat().st_size} bytes, {tablas} tablas con datos)")
    _rotar(carpeta, "lionpickup_*.dump")
    return destino


def restaurar_postgres(archivo: str) -> None:
    dsn = os.getenv("PG_RESTORE_DSN") or config.PG_ADMIN_DSN
    if not dsn:
        raise SystemExit("Define PG_RESTORE_DSN o PG_ADMIN_DSN")
    conninfo, entorno = _pg_args(dsn)
    subprocess.run(
        [_bin("pg_restore"), "--clean", "--if-exists", "--no-owner", "--no-privileges",
         "--single-transaction", f"--dbname={conninfo}", archivo],
        check=True, env=entorno,
    )
    print(f"PostgreSQL restaurado desde {archivo}. Vuelve a ejecutar sql/02_usuarios_roles.sql "
          "para reaplicar los GRANT.")


# --- Redis -------------------------------------------------------------------------

def _redis(url: str | None) -> redis.Redis:
    if not url:
        raise SystemExit("Falta la URL de Redis en .env")
    return redis.Redis.from_url(url, decode_responses=True, socket_timeout=10)


def exportar_redis(cliente) -> dict:
    datos = {}
    for clave in cliente.scan_iter(match=f"{keys.PREFIX}:*", count=500):
        tipo = cliente.type(clave)
        if tipo == "string":
            valor = cliente.get(clave)
        elif tipo == "hash":
            valor = cliente.hgetall(clave)
        elif tipo == "set":
            valor = sorted(cliente.smembers(clave))
        elif tipo == "zset":
            valor = cliente.zrange(clave, 0, -1, withscores=True)
        elif tipo == "list":
            valor = cliente.lrange(clave, 0, -1)
        else:
            continue  # la clave expiro entre SCAN y TYPE
        datos[clave] = {"tipo": tipo, "pttl": cliente.pttl(clave), "valor": valor}
    return datos


def importar_redis(cliente, datos: dict) -> int:
    pipe = cliente.pipeline()  # transaccional: todo o nada
    for clave, d in datos.items():
        pipe.delete(clave)
        v = d["valor"]
        if d["tipo"] == "string":
            pipe.set(clave, v)
        elif d["tipo"] == "hash":
            pipe.hset(clave, mapping=v)
        elif d["tipo"] == "set":
            pipe.sadd(clave, *v)
        elif d["tipo"] == "zset":
            pipe.zadd(clave, {m: s for m, s in v})
        elif d["tipo"] == "list":
            pipe.rpush(clave, *v)
        if d["pttl"] > 0:
            pipe.pexpire(clave, d["pttl"])
    pipe.execute()
    return len(datos)


def respaldar_redis(cliente=None) -> Path:
    cliente = cliente or _redis(os.getenv("REDIS_LECTURA_URL") or config.REDIS_URL)
    carpeta = RAIZ / "redis"
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / f"lpu_{_sello()}.json.gz"
    datos = exportar_redis(cliente)
    with gzip.open(destino, "wt", encoding="utf-8") as f:
        json.dump({"creado_en": int(time.time()), "claves": datos}, f)
    print(f"Redis -> {destino} ({len(datos)} claves)")
    _rotar(carpeta, "lpu_*.json.gz")
    return destino


def restaurar_redis(archivo: str, cliente=None) -> int:
    cliente = cliente or _redis(os.getenv("REDIS_ADMIN_URL") or config.REDIS_URL)
    with gzip.open(archivo, "rt", encoding="utf-8") as f:
        datos = json.load(f)["claves"]
    n = importar_redis(cliente, datos)
    print(f"Redis restaurado: {n} claves desde {archivo}")
    return n


def main() -> None:
    accion = sys.argv[1] if len(sys.argv) > 1 else "todo"
    if accion in ("todo", "postgres"):
        respaldar_postgres()
    if accion in ("todo", "redis"):
        respaldar_redis()
    if accion == "listar":
        for archivo in sorted(RAIZ.glob("*/*")):
            print(f"  {archivo}  {archivo.stat().st_size:>10} bytes")
    if accion == "restaurar-postgres":
        restaurar_postgres(sys.argv[2])
    if accion == "restaurar-redis":
        restaurar_redis(sys.argv[2])


if __name__ == "__main__":
    main()
