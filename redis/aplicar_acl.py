"""Aplica redis/acl.txt con ACL SETUSER, sustituyendo ${VAR} desde el entorno.

    python redis/aplicar_acl.py             # aplica (conecta con REDIS_ADMIN_URL)
    python redis/aplicar_acl.py --mostrar   # solo imprime, contrasenas ocultas

Para Redis autoadministrado (Redis 6+). En Redis Cloud usa el panel; ver acl.txt.
"""

import os
import re
import sys
from pathlib import Path

import redis
from dotenv import load_dotenv

ARCHIVO = Path(__file__).with_name("acl.txt")


def leer_reglas(texto: str, entorno=os.environ) -> list[list[str]]:
    """Devuelve [[usuario, regla, ...], ...]. Falla si falta una variable."""
    comandos = []
    for linea in texto.splitlines():
        linea = linea.strip()
        if not linea.startswith("user "):
            continue
        faltan = [v for v in re.findall(r"\$\{(\w+)\}", linea) if not entorno.get(v)]
        if faltan:
            raise SystemExit(f"Faltan variables de entorno: {', '.join(faltan)}")
        linea = re.sub(r"\$\{(\w+)\}", lambda m: entorno[m.group(1)], linea)
        comandos.append(linea.split()[1:])
    return comandos


def aplicar(cliente, comandos, desactivar_default: bool = True) -> None:
    for usuario, *reglas in comandos:
        if usuario == "default" and not desactivar_default:
            continue
        cliente.execute_command("ACL", "SETUSER", usuario, *reglas)
        print(f"ACL SETUSER {usuario}: OK")


def main() -> None:
    load_dotenv()
    comandos = leer_reglas(ARCHIVO.read_text(encoding="utf-8"))
    if "--mostrar" in sys.argv:
        for usuario, *reglas in comandos:
            ocultas = [">********" if r.startswith(">") else r for r in reglas]
            print("ACL SETUSER", usuario, " ".join(ocultas))
        return
    url = os.getenv("REDIS_ADMIN_URL")
    if not url:
        raise SystemExit("Define REDIS_ADMIN_URL (usuario con permiso para ACL SETUSER)")
    aplicar(redis.Redis.from_url(url, decode_responses=True), comandos)
    print("Listo. Prueba: redis-cli --user lpu_app --pass ... FLUSHALL  -> NOPERM")


if __name__ == "__main__":
    main()
