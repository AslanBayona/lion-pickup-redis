"""Consultas de analitica sobre estructuras compuestas."""

from . import catalog, db, keys


def top_products(limite: int = 5) -> list[dict]:
    """CONSULTA ESPECIALIZADA - ranking de mas vendidos.

    Comando: ZREVRANGE WITHSCORES sobre el Sorted Set del ranking. En Redis
    es una lectura ordenada en O(log N + M), sin recorrer ventas.
    """
    cliente = db.get_client()
    salida = []
    for product_id, unidades in cliente.zrevrange(
        keys.ranking_products(), 0, limite - 1, withscores=True
    ):
        producto = catalog.get_product(product_id)
        salida.append(
            {
                "product_id": product_id,
                "nombre": producto["nombre"] if producto else "(eliminado)",
                "unidades": int(unidades),
            }
        )
    return salida


def product_rank(product_id: str) -> dict | None:
    """CONSULTA ESPECIALIZADA - posicion de un producto en el ranking.

    Comandos: ZREVRANK + ZSCORE.
    """
    cliente = db.get_client()
    posicion = cliente.zrevrank(keys.ranking_products(), product_id)
    if posicion is None:
        return None
    return {
        "product_id": product_id,
        "posicion": posicion + 1,
        "unidades": int(cliente.zscore(keys.ranking_products(), product_id)),
    }


def low_stock(umbral: int = 5) -> list[dict]:
    """READ - productos por debajo de un umbral de inventario."""
    return [
        producto
        for producto in catalog.list_all_products()
        if int(producto["stock"]) <= umbral
    ]


def expirations() -> list[dict]:
    """CONSULTA ESPECIALIZADA - claves con expiracion activa y su TTL.

    Comandos: SCAN + TTL. Deja ver en vivo como Redis cuenta hacia atras.
    """
    cliente = db.get_client()
    salida = []
    for patron, tipo in (
        (f"{keys.PREFIX}:session:*", "sesion"),
        (f"{keys.PREFIX}:cart:*", "carrito"),
        (f"{keys.PREFIX}:hold:*", "apartado"),
    ):
        for clave in cliente.scan_iter(match=patron, count=100):
            salida.append(
                {"clave": clave, "tipo": tipo, "ttl": cliente.ttl(clave)}
            )
    return sorted(salida, key=lambda registro: registro["ttl"])
