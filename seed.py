"""Script de carga inicial (seeding) de la base de datos.

Pobla negocios, productos y un historial minimo para que la demostracion
tenga datos desde el primer momento.

Ejecucion:
    python seed.py            # carga los datos
    python seed.py --limpiar  # borra todas las claves lpu:* y recarga
"""

import sys

from app import catalog, db, keys

NEGOCIOS = [
    ("n001", "Cafeteria Central", "fijo", True),
    ("n002", "Sushi Leon", "fijo", True),
    ("n003", "Brownies de Ana", "temporal", True),
    ("n004", "Tortas El Puma", "temporal", False),
]

PRODUCTOS = [
    ("p001", "n001", "Sandwich de jamon", 48.00, 25),
    ("p002", "n001", "Cafe americano", 28.00, 60),
    ("p003", "n001", "Ensalada Cesar", 65.00, 12),
    ("p004", "n002", "Roll California", 95.00, 18),
    ("p005", "n002", "Gyozas (6 pz)", 72.00, 20),
    ("p006", "n003", "Brownie de nuez", 35.00, 8),
    ("p007", "n003", "Galleta red velvet", 30.00, 4),
    ("p008", "n004", "Torta de milanesa", 55.00, 15),
    ("p009", "n004", "Agua de horchata", 22.00, 30),
]

VENTAS_INICIALES = [("p002", 40), ("p001", 22), ("p006", 15), ("p004", 9), ("p008", 6)]


def limpiar() -> int:
    """Borra todas las claves del namespace lpu:* usando SCAN."""
    cliente = db.get_client()
    borradas = 0
    for clave in cliente.scan_iter(match=f"{keys.PREFIX}:*", count=200):
        cliente.delete(clave)
        borradas += 1
    return borradas


def cargar() -> None:
    """Inserta negocios, productos y el ranking inicial."""
    cliente = db.get_client()

    for business_id, nombre, tipo, verificado in NEGOCIOS:
        catalog.upsert_business(business_id, nombre, tipo, verificado)
    print(f"Negocios cargados: {len(NEGOCIOS)}")

    for product_id, business_id, nombre, precio, stock in PRODUCTOS:
        catalog.upsert_product(product_id, business_id, nombre, precio, stock)
    print(f"Productos cargados: {len(PRODUCTOS)}")

    for product_id, unidades in VENTAS_INICIALES:
        cliente.zincrby(keys.ranking_products(), unidades, product_id)
    print(f"Ranking inicial: {len(VENTAS_INICIALES)} productos")

    cliente.set(keys.order_sequence(), 0)
    print("Contador de folios reiniciado en 0")


def main() -> None:
    try:
        db.ping()
    except Exception as error:  # noqa: BLE001
        print(f"No se pudo conectar a Redis: {error}")
        print("Revisa las credenciales del archivo .env")
        sys.exit(1)

    if "--limpiar" in sys.argv:
        print(f"Claves borradas: {limpiar()}")

    cargar()
    print("\nBase de datos lista.")


if __name__ == "__main__":
    main()
