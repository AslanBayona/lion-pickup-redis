"""Carga inicial de Redis a partir de PostgreSQL (fuente de verdad).

Antes: cargar PostgreSQL con sql/01_esquema.sql, 02_usuarios_roles.sql y
03_datos_prueba.sql.

Ejecucion:
    python seed.py            # sincroniza catalogo, ranking y folio
    python seed.py --limpiar  # borra todas las claves lpu:* y recarga
"""

import sys

from app import db, keys, pg, sync


def limpiar() -> int:
    """Borra todas las claves del namespace lpu:* usando SCAN."""
    cliente = db.get_client()
    borradas = 0
    for clave in cliente.scan_iter(match=f"{keys.PREFIX}:*", count=200):
        cliente.delete(clave)
        borradas += 1
    return borradas


def main() -> None:
    try:
        db.ping()
        pg.get_conn()
    except Exception as error:  # noqa: BLE001
        print(f"No se pudo conectar: {error}")
        print("Revisa REDIS_URL y PG_DSN en el archivo .env")
        sys.exit(1)

    if "--limpiar" in sys.argv:
        print(f"Claves borradas: {limpiar()}")

    resultado = sync.sync_from_postgres()
    print(f"Productos sincronizados: {resultado['productos']}")
    print(f"Ranking reconstruido con {resultado['ranking']} productos")
    print(f"Folio de pedidos >= LPU{resultado['folio']:05d}")
    print("\nBase de datos lista.")


if __name__ == "__main__":
    main()
