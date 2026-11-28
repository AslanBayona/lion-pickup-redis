"""Prueba de humo de ambas bases.

Redis: fakeredis (en memoria) con los usuarios de redis/acl.txt aplicados;
toda la prueba corre como lpu_app, asi se valida que la lista de comandos
del ACL alcanza y que lo prohibido se rechaza.

PostgreSQL: una base de PRUEBA real, ya cargada con los tres scripts de sql/.
Escribe pedidos, asi que no la apuntes a produccion:

    pip install fakeredis lupa
    $env:TEST_PG_DSN       = "postgresql://lpu_app:...@localhost:5432/lionpickup_test"
    $env:TEST_PG_ADMIN_DSN = "postgresql://lpu_admin:...@localhost:5432/lionpickup_test"
    python tests/smoke_test.py
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fakeredis
import redis

from app import analytics, cart, catalog, config, db, demo, keys, orders, pg, sessions, sync

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "redis"))
import aplicar_acl  # noqa: E402
import respaldo  # noqa: E402

if not os.getenv("TEST_PG_DSN") or not os.getenv("TEST_PG_ADMIN_DSN"):
    sys.exit("Define TEST_PG_DSN y TEST_PG_ADMIN_DSN (base de prueba). Ver docstring.")
config.PG_DSN = os.environ["TEST_PG_DSN"]
config.PG_ADMIN_DSN = os.environ["TEST_PG_ADMIN_DSN"]

fallos = 0


def check(descripcion: str, condicion: bool) -> None:
    global fallos
    print(f"  [{'OK ' if condicion else 'FAIL'}] {descripcion}")
    if not condicion:
        fallos += 1


def rechazado(funcion) -> bool:
    try:
        funcion()
    except (redis.exceptions.NoPermissionError, redis.exceptions.ResponseError,
            redis.exceptions.AuthenticationError):
        return True
    return False


def stock_redis(pid):
    return int(catalog.get_product(pid)["stock"])


# fakeredis toma el SHA y los ARGV de EVAL/EVALSHA como si fueran claves;
# Redis real solo revisa las `numkeys` claves declaradas. Se imita a Redis real.
from fakeredis.model import _acl  # noqa: E402

_get_keys_original = _acl.UserAccessControlList._get_keys


def _get_keys_como_redis(self, command_info, fields):
    if fields and fields[0].lower() in (b"eval", b"evalsha"):
        return fields[3 : 3 + int(fields[2])]
    return _get_keys_original(self, command_info, fields)


_acl.UserAccessControlList._get_keys = _get_keys_como_redis

print("\n0) Seguridad Redis: ACL de redis/acl.txt")
servidor = fakeredis.FakeServer()
admin = fakeredis.FakeRedis(server=servidor, decode_responses=True)
entorno = {"REDIS_ADMIN_PASSWORD": "a", "REDIS_APP_PASSWORD": "b", "REDIS_LECTURA_PASSWORD": "c"}
reglas = aplicar_acl.leer_reglas(aplicar_acl.ARCHIVO.read_text(encoding="utf-8"), entorno)
aplicar_acl.aplicar(admin, reglas, desactivar_default=False)
app_cli = fakeredis.FakeRedis(server=servidor, username="lpu_app", password="b", decode_responses=True)
lectura = fakeredis.FakeRedis(server=servidor, username="lpu_lectura", password="c", decode_responses=True)
check("lpu_app no puede FLUSHALL", rechazado(app_cli.flushall))
check("lpu_app no puede escribir fuera de lpu:*", rechazado(lambda: app_cli.set("otra:clave", 1)))
check("lpu_app no puede KEYS", rechazado(lambda: app_cli.keys("*")))
check("lpu_lectura no puede escribir", rechazado(lambda: lectura.set("lpu:x", 1)))
check("contrasena incorrecta rechazada", rechazado(
    lambda: fakeredis.FakeRedis(server=servidor, username="lpu_app", password="mal").ping()))
db.set_client(app_cli)  # el resto de la prueba corre con privilegios minimos

print("\n1) Sincronizacion PostgreSQL -> Redis")
resultado = sync.sync_from_postgres()
check("catalogo cargado desde PostgreSQL", resultado["productos"] >= 9)
check("stock Redis = stock PostgreSQL", stock_redis("p001") == pg.get_producto("p001")["stock"])
check("ranking reconstruido desde ventas", len(analytics.top_products()) >= 1)
check("folio no repite los de PostgreSQL", int(app_cli.get(keys.order_sequence())) >= pg.max_folio())

print("\n2) Sesiones (TTL) con usuario de PostgreSQL")
usuario = pg.get_usuario("u001")
check("usuario leido de PostgreSQL", usuario is not None and usuario["nombre"] == "Aslan")
token = sessions.login("u001", usuario["nombre"], usuario["rol"])
check("sesion con TTL", sessions.get_session(token)["ttl_restante"] > 0)
check("SCAN de sesiones activas", len(sessions.active_sessions()) == 1)

print("\n3) Carrito")
cart.clear_cart("u001")
check("alta en carrito", cart.add_item("u001", "p001", 2) == 2)
cart.add_item("u001", "p002", 3)
check("producto inexistente rechazado", cart.add_item("u001", "pXXX", 1) is None)
carrito = cart.get_cart("u001")
check("total calculado", carrito["total"] == round(48.0 * 2 + 28.0 * 3, 2))

print("\n4) Apartado -> pedido en PostgreSQL (transaccion)")
pg_previo = pg.get_producto("p001")["stock"]
redis_previo = stock_redis("p001")
apartado = orders.create_hold("u001")
order_id = apartado["order_id"]
check("apartado creado", "order_id" in apartado)
check("Redis reserva stock", stock_redis("p001") == redis_previo - 2)
check("PostgreSQL aun no descuenta", pg.get_producto("p001")["stock"] == pg_previo)
check("copia de items sin TTL", app_cli.ttl(keys.hold_items(order_id)) == -1)
liberado = orders.release_hold(order_id)
check("pedido liberado", liberado and liberado["estado"] == "liberado")
check("segunda liberacion rechazada", orders.release_hold(order_id) is None)
check("pedido guardado en PostgreSQL", pg.pedido_existe(order_id))
check("PostgreSQL descuenta stock fisico", pg.get_producto("p001")["stock"] == pg_previo - 2)
check("lineas del pedido", len(pg.detalle_pedido(order_id)) == 2)
check("kardex registra la venta", pg.kardex("p001", 1)[0]["cantidad"] == -2)
check("Redis sin restos del apartado", not app_cli.exists(keys.hold(order_id), keys.hold_items(order_id)))
check("historial en Redis", len(orders.order_history("u001")) == 1)
check("Redis y PostgreSQL cuadran", stock_redis("p001") == pg.get_producto("p001")["stock"])
check("reintento idempotente por folio",
      pg.crear_pedido(order_id, "u001", [{"product_id": "p001", "cantidad": 2, "precio": 48}])
      == pg.crear_pedido(order_id, "u001", [{"product_id": "p001", "cantidad": 2, "precio": 48}]))
check("PostgreSQL no se descuenta dos veces", pg.get_producto("p001")["stock"] == pg_previo - 2)

print("\n5) Fallo en PostgreSQL -> ROLLBACK y el apartado sobrevive")
catalog.adjust_stock("p003", 1000)  # Redis cree que hay mucho; PostgreSQL no
cart.add_item("u001", "p003", 500)
grande = orders.create_hold("u001")["order_id"]
try:
    orders.release_hold(grande)
    check("StockInsuficiente lanzado", False)
except pg.StockInsuficiente:
    check("StockInsuficiente lanzado", True)
check("apartado regresa a 'apartado'", orders.get_hold(grande)["estado"] == "apartado")
check("apartado recupera su TTL", orders.get_hold(grande)["ttl_restante"] > 0)
check("pedido NO quedo en PostgreSQL", not pg.pedido_existe(grande))
orders.cancel_hold(grande)
catalog.adjust_stock("p003", -1000)

print("\n6) Cancelacion y reconciliacion sin devoluciones dobles")
cart.add_item("u001", "p002", 1)
c = orders.create_hold("u001")["order_id"]
antes = stock_redis("p002")
check("cancelacion exitosa", orders.cancel_hold(c) is True)
check("segunda cancelacion no hace nada", orders.cancel_hold(c) is False)
check("stock devuelto una sola vez", stock_redis("p002") == antes + 1)
cart.add_item("u001", "p002", 4)
v = orders.create_hold("u001")["order_id"]
antes = stock_redis("p002")
app_cli.delete(keys.hold(v))  # simula el vencimiento del TTL
check("vencido detectado", v in orders.reconcile_expired_holds())
check("vencido devuelve inventario", stock_redis("p002") == antes + 4)
check("reconciliar otra vez no duplica", v not in orders.reconcile_expired_holds()
      and stock_redis("p002") == antes + 4)
check("cancelar un vencido no devuelve", orders.cancel_hold(v) is False)

print("\n7) Liberacion abandonada (caida entre PostgreSQL y Redis)")
cart.add_item("u001", "p009", 1)
a = orders.create_hold("u001")["order_id"]
datos = dict(app_cli.hgetall(keys.hold(a)))
app_cli.hset(keys.hold(a), mapping={"estado": "liberando", "liberando_en": int(time.time()) - 120})
app_cli.persist(keys.hold(a))
pg.crear_pedido(a, "u001", json.loads(datos["items"]))  # PostgreSQL alcanzo a confirmar
orders.reconcile_expired_holds()
check("reconciliar completa la liberacion", not app_cli.exists(keys.hold(a))
      and app_cli.exists(keys.order(a)))
check("Redis y PostgreSQL cuadran (p009)", stock_redis("p009") == pg.get_producto("p009")["stock"])

print("\n8) Seguridad PostgreSQL: rol_cliente")
def cambiar_precio_como_app():
    with pg.transaccion(pg.get_conn("app")) as cur:
        cur.execute("UPDATE lpu.productos SET precio = 1 WHERE product_id = 'p001'")
try:
    cambiar_precio_como_app()
    check("lpu_app no puede cambiar precios", False)
except Exception as error:  # noqa: BLE001
    check("lpu_app no puede cambiar precios", "permission denied" in str(error))
check("lpu_admin si puede", pg.cambiar_precio("p001", 48.0) is True)

print("\n9) Concurrencia")
r = demo.redis_ultima_unidad(12)
check(f"Redis: 12 hilos, 1 apartado ({len(r['ganadores'])})", len(r["ganadores"]) == 1)
check("Redis: stock nunca negativo", r["stock_final"] == 0)
check("Redis: doble cancelacion devuelve 1 vez", r["cancelaciones_exitosas"] == 1
      and r["stock_tras_cancelar"] == 1)
p = demo.postgres_ultima_unidad(6)
check(f"PostgreSQL: 6 transacciones, 1 venta ({p['vendidos']})", p["vendidos"] == 1)
check("PostgreSQL: stock final 0", p["stock_final"] == 0)
b = demo.postgres_bloqueo(1.5)
check(f"FOR UPDATE bloquea a B ({b['espera_b']} s)", b["espera_b"] >= 1.0)

print("\n10) Consultas eficientes (EXPLAIN)")
plan = "\n".join(pg.explain(
    "SELECT folio FROM lpu.pedidos WHERE user_id = %s ORDER BY creado_en DESC LIMIT 10", ("u001",),
    sin_seqscan=True))
check("historial usa idx_pedidos_usuario_fecha", "idx_pedidos_usuario_fecha" in plan)
check("vista de ventas por negocio", len(pg.ventas_por_negocio()) == 4)

print("\n11) Respaldo logico de Redis")
exportado = respaldo.exportar_redis(lectura)
check("lpu_lectura exporta el namespace", len(exportado) > 10)
destino = fakeredis.FakeRedis(decode_responses=True)
check("restauracion completa", respaldo.importar_redis(destino, exportado) == len(exportado))
check("restauracion fiel", respaldo.exportar_redis(destino).keys() == exportado.keys()
      and destino.hgetall(keys.product("p001")) == app_cli.hgetall(keys.product("p001")))
check("TTL conservado", 0 < destino.ttl(keys.session(token)) <= config.SESSION_TTL)

print(f"\n{'=' * 52}")
if fallos:
    print(f"PRUEBAS CON FALLOS: {fallos}")
    sys.exit(1)
print("TODAS LAS PRUEBAS PASARON")
