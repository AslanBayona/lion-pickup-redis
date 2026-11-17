"""Apartados (holds) y pedidos liberados.

Regla de negocio de Lion Pick Up:
  - El apartado reserva el inventario y expira solo a los HOLD_TTL segundos.
  - Al liberar el pedido se registra la venta y se actualiza el ranking.
  - Si el apartado vence sin liberarse, el inventario se devuelve al
    reconciliar (ver reconcile_expired_holds).
"""

import json
import time

from . import cart, catalog, config, db, keys


def create_hold(user_id: str) -> dict | None:
    """CREATE - convierte el carrito en un apartado con expiracion.

    Comandos: INCR (folio) + HINCRBY (reserva de stock) + HSET + EXPIRE + SADD.
    """
    cliente = db.get_client()
    carrito = cart.get_cart(user_id)
    if not carrito["lineas"]:
        return None

    # Verificacion de inventario antes de reservar.
    for linea in carrito["lineas"]:
        producto = catalog.get_product(linea["product_id"])
        if producto is None or int(producto["stock"]) < linea["cantidad"]:
            return {
                "error": f"Sin inventario suficiente de {linea['nombre']}",
            }

    folio = cliente.incr(keys.order_sequence())
    order_id = f"LPU{folio:05d}"

    pipe = cliente.pipeline()
    for linea in carrito["lineas"]:
        pipe.hincrby(keys.product(linea["product_id"]), "stock", -linea["cantidad"])
    pipe.hset(
        keys.hold(order_id),
        mapping={
            "order_id": order_id,
            "user_id": user_id,
            "total": carrito["total"],
            "estado": "apartado",
            "creado_en": int(time.time()),
            "items": json.dumps(
                [
                    {"product_id": l["product_id"], "cantidad": l["cantidad"]}
                    for l in carrito["lineas"]
                ]
            ),
        },
    )
    pipe.expire(keys.hold(order_id), config.HOLD_TTL)
    pipe.sadd(keys.holds_index(), order_id)
    pipe.delete(keys.cart(user_id))
    pipe.execute()

    return {
        "order_id": order_id,
        "total": carrito["total"],
        "expira_en": config.HOLD_TTL,
    }


def get_hold(order_id: str) -> dict | None:
    """READ - apartado pendiente con su tiempo de vida restante.

    Comandos: HGETALL + TTL.
    """
    cliente = db.get_client()
    datos = cliente.hgetall(keys.hold(order_id))
    if not datos:
        return None
    datos["ttl_restante"] = cliente.ttl(keys.hold(order_id))
    datos["items"] = json.loads(datos["items"])
    return datos


def release_hold(order_id: str) -> dict | None:
    """UPDATE - libera el apartado: queda como pedido confirmado.

    Comandos: HSET (pedido definitivo sin TTL) + ZINCRBY (ranking) +
    LPUSH y LTRIM (historial acotado) + DEL + SREM.
    """
    cliente = db.get_client()
    apartado = get_hold(order_id)
    if apartado is None:
        return None

    user_id = apartado["user_id"]
    pipe = cliente.pipeline()
    pipe.hset(
        keys.order(order_id),
        mapping={
            "order_id": order_id,
            "user_id": user_id,
            "total": apartado["total"],
            "estado": "liberado",
            "liberado_en": int(time.time()),
            "items": json.dumps(apartado["items"]),
        },
    )
    for item in apartado["items"]:
        pipe.zincrby(keys.ranking_products(), item["cantidad"], item["product_id"])
    pipe.lpush(keys.user_orders(user_id), order_id)
    pipe.ltrim(keys.user_orders(user_id), 0, 9)  # solo los 10 mas recientes
    pipe.delete(keys.hold(order_id))
    pipe.srem(keys.holds_index(), order_id)
    pipe.execute()

    return {
        "order_id": order_id,
        "estado": "liberado",
        "total": float(apartado["total"]),
    }


def cancel_hold(order_id: str) -> bool:
    """DELETE - cancela el apartado y devuelve el inventario reservado.

    Comandos: HINCRBY + DEL + SREM.
    """
    cliente = db.get_client()
    apartado = get_hold(order_id)
    if apartado is None:
        return False
    pipe = cliente.pipeline()
    for item in apartado["items"]:
        pipe.hincrby(keys.product(item["product_id"]), "stock", item["cantidad"])
    pipe.delete(keys.hold(order_id))
    pipe.srem(keys.holds_index(), order_id)
    pipe.execute()
    return True


def reconcile_expired_holds() -> list[str]:
    """CONSULTA ESPECIALIZADA - detecta apartados vencidos por TTL.

    El Set lpu:holds guarda los folios emitidos; el hash del apartado
    desaparece solo cuando vence su TTL. Si un folio sigue en el Set pero
    su hash ya no existe, el apartado expiro: se libera su reserva.

    Comandos: SMEMBERS + EXISTS + SREM.
    """
    cliente = db.get_client()
    vencidos = []
    for order_id in list(cliente.smembers(keys.holds_index())):
        if not cliente.exists(keys.hold(order_id)):
            cliente.srem(keys.holds_index(), order_id)
            vencidos.append(order_id)
    return vencidos


def order_history(user_id: str, limite: int = 10) -> list[dict]:
    """READ - historial reciente del usuario.

    Comandos: LRANGE + HGETALL.
    """
    cliente = db.get_client()
    salida = []
    for order_id in cliente.lrange(keys.user_orders(user_id), 0, limite - 1):
        datos = cliente.hgetall(keys.order(order_id))
        if datos:
            datos["items"] = json.loads(datos["items"])
            salida.append(datos)
    return salida
