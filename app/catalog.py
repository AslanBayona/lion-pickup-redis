"""Catalogo de negocios y productos (Hashes + Sets)."""

from . import db, keys


def upsert_business(business_id: str, nombre: str, tipo: str, verificado: bool = False) -> None:
    """CREATE / UPDATE - alta o actualizacion de un negocio.

    tipo: 'fijo' (cobra en la app) o 'temporal' (solo apartado).
    Comandos: HSET + SADD al indice de negocios.
    """
    cliente = db.get_client()
    pipe = cliente.pipeline()
    pipe.hset(
        keys.business(business_id),
        mapping={
            "nombre": nombre,
            "tipo": tipo,
            "verificado": int(verificado),
        },
    )
    pipe.sadd(keys.businesses_index(), business_id)
    pipe.execute()


def upsert_product(
    product_id: str, business_id: str, nombre: str, precio: float, stock: int
) -> None:
    """CREATE / UPDATE - alta o actualizacion de un producto.

    Comandos: HSET + SADD al Set de productos del negocio.
    """
    cliente = db.get_client()
    pipe = cliente.pipeline()
    pipe.hset(
        keys.product(product_id),
        mapping={
            "nombre": nombre,
            "business_id": business_id,
            "precio": precio,
            "stock": stock,
        },
    )
    pipe.sadd(keys.business_products(business_id), product_id)
    pipe.execute()


def get_product(product_id: str) -> dict | None:
    """READ - lectura directa por clave.

    Comando: HGETALL.
    """
    datos = db.get_client().hgetall(keys.product(product_id))
    return datos or None


def list_businesses() -> list[dict]:
    """READ - negocios registrados.

    Comandos: SMEMBERS + HGETALL.
    """
    cliente = db.get_client()
    salida = []
    for business_id in sorted(cliente.smembers(keys.businesses_index())):
        datos = cliente.hgetall(keys.business(business_id))
        if datos:
            datos["business_id"] = business_id
            salida.append(datos)
    return salida


def list_products(business_id: str) -> list[dict]:
    """READ - productos de un negocio.

    Comandos: SMEMBERS sobre el Set del negocio + HGETALL por producto.
    """
    cliente = db.get_client()
    salida = []
    for product_id in sorted(cliente.smembers(keys.business_products(business_id))):
        datos = cliente.hgetall(keys.product(product_id))
        if datos:
            datos["product_id"] = product_id
            salida.append(datos)
    return salida


def list_all_products() -> list[dict]:
    """CONSULTA ESPECIALIZADA - recorrido del namespace de productos con SCAN."""
    cliente = db.get_client()
    salida = []
    for clave in cliente.scan_iter(match=keys.product_pattern(), count=100):
        datos = cliente.hgetall(clave)
        if datos:
            datos["product_id"] = clave.split(":")[-1]
            salida.append(datos)
    return sorted(salida, key=lambda p: p["product_id"])


def update_price(product_id: str, precio: float) -> bool:
    """UPDATE - cambia un solo campo del hash.

    Comando: HSET.
    """
    cliente = db.get_client()
    if not cliente.exists(keys.product(product_id)):
        return False
    cliente.hset(keys.product(product_id), "precio", precio)
    return True


def adjust_stock(product_id: str, delta: int) -> int | None:
    """UPDATE - incremento/decremento atomico de inventario.

    Comando: HINCRBY. Es atomico, por eso dos clientes que compran al mismo
    tiempo no pueden dejar el stock inconsistente.
    """
    cliente = db.get_client()
    if not cliente.exists(keys.product(product_id)):
        return None
    return cliente.hincrby(keys.product(product_id), "stock", delta)


def delete_product(product_id: str) -> bool:
    """DELETE - baja del producto y limpieza de las referencias.

    Comandos: HGET + SREM + ZREM + DEL.
    """
    cliente = db.get_client()
    business_id = cliente.hget(keys.product(product_id), "business_id")
    if business_id is None:
        return False
    pipe = cliente.pipeline()
    pipe.srem(keys.business_products(business_id), product_id)
    pipe.zrem(keys.ranking_products(), product_id)
    pipe.delete(keys.product(product_id))
    pipe.execute()
    return True
