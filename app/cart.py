"""Carrito de compra: Hash con expiracion (producto_id -> cantidad)."""

from . import catalog, config, db, keys


def add_item(user_id: str, product_id: str, cantidad: int = 1) -> int | None:
    """CREATE / UPDATE - agrega unidades y reinicia la ventana de expiracion.

    Comandos: HINCRBY + EXPIRE. El carrito vive CART_TTL desde la ultima
    interaccion, asi que un carrito abandonado se borra solo.
    """
    if catalog.get_product(product_id) is None:
        return None
    cliente = db.get_client()
    pipe = cliente.pipeline()
    pipe.hincrby(keys.cart(user_id), product_id, cantidad)
    pipe.expire(keys.cart(user_id), config.CART_TTL)
    resultado = pipe.execute()
    return resultado[0]


def set_item(user_id: str, product_id: str, cantidad: int) -> bool:
    """UPDATE - fija una cantidad exacta.

    Comandos: HSET + EXPIRE.
    """
    if catalog.get_product(product_id) is None:
        return False
    cliente = db.get_client()
    pipe = cliente.pipeline()
    pipe.hset(keys.cart(user_id), product_id, cantidad)
    pipe.expire(keys.cart(user_id), config.CART_TTL)
    pipe.execute()
    return True


def remove_item(user_id: str, product_id: str) -> bool:
    """DELETE - quita una linea del carrito.

    Comando: HDEL.
    """
    return bool(db.get_client().hdel(keys.cart(user_id), product_id))


def clear_cart(user_id: str) -> bool:
    """DELETE - vacia el carrito completo.

    Comando: DEL.
    """
    return bool(db.get_client().delete(keys.cart(user_id)))


def get_cart(user_id: str) -> dict:
    """READ - carrito con precios, importes y expiracion restante.

    Comandos: HGETALL + TTL + HGETALL por producto.
    """
    cliente = db.get_client()
    crudo = cliente.hgetall(keys.cart(user_id))
    lineas = []
    total = 0.0
    for product_id, cantidad in crudo.items():
        producto = catalog.get_product(product_id)
        if producto is None:
            continue
        cantidad = int(cantidad)
        precio = float(producto["precio"])
        importe = precio * cantidad
        total += importe
        lineas.append(
            {
                "product_id": product_id,
                "nombre": producto["nombre"],
                "business_id": producto["business_id"],
                "precio": precio,
                "cantidad": cantidad,
                "importe": importe,
            }
        )
    return {
        "user_id": user_id,
        "lineas": sorted(lineas, key=lambda linea: linea["product_id"]),
        "total": round(total, 2),
        "ttl_restante": cliente.ttl(keys.cart(user_id)),
    }
