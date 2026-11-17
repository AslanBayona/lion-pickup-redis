"""Prueba de humo: recorre CRUD, TTL y consultas especializadas.

Usa fakeredis (Redis en memoria) para validar la logica sin consumir la
instancia en la nube:

    pip install fakeredis
    python tests/smoke_test.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fakeredis

from app import analytics, cart, catalog, db, keys, orders, sessions

db.set_client(fakeredis.FakeRedis(decode_responses=True))

fallos = 0


def check(descripcion: str, condicion: bool) -> None:
    global fallos
    print(f"  [{'OK ' if condicion else 'FAIL'}] {descripcion}")
    if not condicion:
        fallos += 1


print("\n1) Catalogo (CREATE / READ / UPDATE / DELETE)")
catalog.upsert_business("n001", "Cafeteria Central", "fijo", True)
catalog.upsert_product("p001", "n001", "Sandwich de jamon", 48.0, 10)
catalog.upsert_product("p002", "n001", "Cafe americano", 28.0, 20)
check("producto creado", catalog.get_product("p001") is not None)
check("negocio listado", len(catalog.list_businesses()) == 1)
check("productos del negocio", len(catalog.list_products("n001")) == 2)
check("SCAN de productos", len(catalog.list_all_products()) == 2)
catalog.update_price("p001", 52.0)
check("precio actualizado", float(catalog.get_product("p001")["precio"]) == 52.0)
check("HINCRBY de stock", catalog.adjust_stock("p002", -5) == 15)
catalog.upsert_product("p999", "n001", "Temporal", 10.0, 1)
check("producto eliminado", catalog.delete_product("p999") is True)
check("producto ya no existe", catalog.get_product("p999") is None)

print("\n2) Sesiones (TTL)")
token = sessions.login("u001", "Aslan", "usuario")
sesion = sessions.get_session(token)
check("sesion creada", sesion is not None and sesion["nombre"] == "Aslan")
check("TTL asignado", sesion["ttl_restante"] > 0)
check("renovacion de TTL", sessions.renew(token) is True)
check("cambio de rol", sessions.touch_role(token, "negocio") is True)
check("SCAN de sesiones activas", len(sessions.active_sessions()) == 1)

print("\n3) Carrito (Hash con expiracion)")
check("alta en carrito", cart.add_item("u001", "p001", 2) == 2)
cart.add_item("u001", "p002", 3)
carrito = cart.get_cart("u001")
check("dos lineas en el carrito", len(carrito["lineas"]) == 2)
check("total calculado", carrito["total"] == 52.0 * 2 + 28.0 * 3)
check("TTL del carrito", carrito["ttl_restante"] > 0)
check("producto inexistente rechazado", cart.add_item("u001", "pXXX", 1) is None)
check("linea quitada", cart.remove_item("u001", "p002") is True)
check("carrito con una linea", len(cart.get_cart("u001")["lineas"]) == 1)

print("\n4) Apartado y liberacion de pedido")
stock_previo = int(catalog.get_product("p001")["stock"])
apartado = orders.create_hold("u001")
check("apartado creado", apartado is not None and "order_id" in apartado)
order_id = apartado["order_id"]
check("stock reservado", int(catalog.get_product("p001")["stock"]) == stock_previo - 2)
check("carrito vaciado tras apartar", cart.get_cart("u001")["lineas"] == [])
detalle = orders.get_hold(order_id)
check("apartado con TTL", detalle is not None and detalle["ttl_restante"] > 0)
liberado = orders.release_hold(order_id)
check("pedido liberado", liberado is not None and liberado["estado"] == "liberado")
check("total del pedido es numerico", isinstance(liberado["total"], float))
check("apartado ya no existe", orders.get_hold(order_id) is None)
check("historial con un pedido", len(orders.order_history("u001")) == 1)

print("\n5) Cancelacion y reconciliacion")
cart.add_item("u001", "p002", 1)
apartado2 = orders.create_hold("u001")
stock_reservado = int(catalog.get_product("p002")["stock"])
check("cancelacion exitosa", orders.cancel_hold(apartado2["order_id"]) is True)
check("stock devuelto", int(catalog.get_product("p002")["stock"]) == stock_reservado + 1)
cart.add_item("u001", "p002", 1)
apartado3 = orders.create_hold("u001")
db.get_client().delete(keys.hold(apartado3["order_id"]))  # simula el vencimiento del TTL
check("vencido detectado", apartado3["order_id"] in orders.reconcile_expired_holds())

print("\n6) Analitica (Sorted Set y SCAN)")
top = analytics.top_products()
check("ranking con resultados", len(top) >= 1)
check("ranking ordenado", top == sorted(top, key=lambda p: -p["unidades"]))
check("posicion en el ranking", analytics.product_rank("p001") is not None)
check("inventario bajo", isinstance(analytics.low_stock(100), list))
check("claves con TTL", len(analytics.expirations()) >= 1)

print(f"\n{'=' * 52}")
if fallos:
    print(f"PRUEBAS CON FALLOS: {fallos}")
    sys.exit(1)
print("TODAS LAS PRUEBAS PASARON")
