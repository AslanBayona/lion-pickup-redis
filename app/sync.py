"""Reconciliacion PostgreSQL -> Redis.

PostgreSQL es la fuente de verdad del catalogo y de las ventas. Redis guarda
una copia de lectura rapida y el stock DISPONIBLE PARA APARTAR:

    stock_redis = stock_postgres - unidades en apartados vivos

No se sincronizan en tiempo real a proposito: un apartado descuenta stock en
Redis (milisegundos, miles por minuto en hora pico) pero NO en PostgreSQL;
solo la venta confirmada (liberacion) toca la existencia fisica. Esta funcion
recalcula la copia de Redis desde PostgreSQL cuando se carga la base, cuando
un administrador cambia el catalogo o cuando se sospecha divergencia.
"""

import json

from . import catalog, db, keys, pg


def _reservado() -> dict[str, int]:
    """Unidades apartadas por producto (apartados vivos o en liberacion)."""
    cliente = db.get_client()
    total: dict[str, int] = {}
    for order_id in cliente.smembers(keys.holds_index()):
        crudo = cliente.get(keys.hold_items(order_id))
        if crudo is None or not cliente.exists(keys.hold(order_id)):
            continue  # vencido: reconcile_expired_holds lo devolvera
        for item in json.loads(crudo):
            total[item["product_id"]] = total.get(item["product_id"], 0) + item["cantidad"]
    return total


def sync_product(producto: dict, reservado: dict[str, int] | None = None) -> None:
    reservado = _reservado() if reservado is None else reservado
    catalog.upsert_product(
        producto["product_id"], producto["business_id"], producto["nombre"],
        float(producto["precio"]), producto["stock"] - reservado.get(producto["product_id"], 0),
    )


def sync_from_postgres() -> dict:
    """Recarga negocios, productos, ranking y folio de Redis desde PostgreSQL.

    shortcut: no bloquea apartados que se creen durante la recarga; correr en
    ventana de mantenimiento o con la app detenida.
    """
    cliente = db.get_client()
    for n in pg.negocios():
        catalog.upsert_business(n["business_id"], n["nombre"], n["tipo"], n["verificado"])

    reservado = _reservado()
    productos = pg.productos()
    for p in productos:
        sync_product(p, reservado)

    ventas = pg.unidades_vendidas()
    pipe = cliente.pipeline()  # MULTI/EXEC: el ranking se reemplaza de golpe
    pipe.delete(keys.ranking_products())
    if ventas:
        pipe.zadd(keys.ranking_products(), ventas)
    pipe.execute()

    # El folio de Redis nunca debe repetir uno ya guardado en PostgreSQL.
    maximo = pg.max_folio()
    if int(cliente.get(keys.order_sequence()) or 0) < maximo:
        cliente.set(keys.order_sequence(), maximo)

    return {"productos": len(productos), "ranking": len(ventas), "folio": maximo}
