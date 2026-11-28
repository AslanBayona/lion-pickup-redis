"""Demostraciones de concurrencia para el video.

Ambas lanzan N hilos que compiten por la ULTIMA unidad de un producto de
prueba. El resultado correcto es exactamente 1 ganador. Al final limpian
todo lo que crearon.
"""

import threading
import time

from . import cart, catalog, db, keys, orders, pg

PRODUCTO_DEMO = "pdemo"


def _correr(n: int, tarea) -> list:
    barrera = threading.Barrier(n)  # todos arrancan al mismo tiempo
    resultados = [None] * n

    def hilo(i):
        barrera.wait()
        try:
            resultados[i] = tarea(i)
        except Exception as error:  # noqa: BLE001
            resultados[i] = error

    hilos = [threading.Thread(target=hilo, args=(i,)) for i in range(n)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    return resultados


def redis_ultima_unidad(n: int = 10) -> dict:
    """N usuarios apartan la ultima unidad al mismo tiempo (script Lua)."""
    catalog.upsert_product(PRODUCTO_DEMO, "n001", "Producto demo", 10.0, 1)
    for i in range(n):
        cart.add_item(f"udemo{i}", PRODUCTO_DEMO, 1)
    try:
        resultados = _correr(n, lambda i: orders.create_hold(f"udemo{i}"))
        ganadores = [r["order_id"] for r in resultados if isinstance(r, dict) and "order_id" in r]
        stock_final = int(catalog.get_product(PRODUCTO_DEMO)["stock"])
        # Doble cancelacion concurrente del apartado ganador: solo una devuelve stock.
        dobles = _correr(2, lambda i: orders.cancel_hold(ganadores[0])) if ganadores else []
        stock_tras_cancelar = int(catalog.get_product(PRODUCTO_DEMO)["stock"])
    finally:
        for i in range(n):
            cart.clear_cart(f"udemo{i}")
        catalog.delete_product(PRODUCTO_DEMO)
    return {
        "hilos": n, "ganadores": ganadores, "stock_final": stock_final,
        "cancelaciones_exitosas": sum(1 for d in dobles if d is True),
        "stock_tras_cancelar": stock_tras_cancelar,
    }


def _limpiar_pg() -> None:
    with pg.transaccion(pg.get_conn("admin")) as cur:
        cur.execute("DELETE FROM lpu.movimientos_inventario WHERE product_id = %s", (PRODUCTO_DEMO,))
        cur.execute("DELETE FROM lpu.pedidos WHERE folio LIKE 'DEMO%%'")
        cur.execute("DELETE FROM lpu.productos WHERE product_id = %s", (PRODUCTO_DEMO,))


def postgres_ultima_unidad(n: int = 5) -> dict:
    """N transacciones compran la ultima unidad (SELECT ... FOR UPDATE)."""
    _limpiar_pg()
    pg.guardar_producto(PRODUCTO_DEMO, "n001", "Producto demo", 10.0, 1)
    folios = [f"DEMO{int(time.time()) % 100000:05d}{i:02d}" for i in range(n)]
    item = [{"product_id": PRODUCTO_DEMO, "cantidad": 1, "precio": 10.0}]

    def comprar(i):
        conn = pg.connect()  # conexion propia: simula otro proceso
        try:
            inicio = time.perf_counter()
            pg.crear_pedido(folios[i], "u001", item, conn=conn)
            return ("vendido", round(time.perf_counter() - inicio, 3))
        except pg.StockInsuficiente:
            return ("sin stock", round(time.perf_counter() - inicio, 3))
        finally:
            conn.close()

    try:
        resultados = _correr(n, comprar)
        stock_final = pg.get_producto(PRODUCTO_DEMO)["stock"]
    finally:
        _limpiar_pg()
    return {
        "hilos": n,
        "resultados": resultados,
        "vendidos": sum(1 for r in resultados if isinstance(r, tuple) and r[0] == "vendido"),
        "stock_final": stock_final,
    }


def postgres_bloqueo(segundos: float = 3.0) -> dict:
    """Muestra la espera: A toma el candado de una fila, B queda bloqueada."""
    tiempos = {}

    def transaccion_a():
        conn = pg.connect()
        try:
            conn.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            conn.execute("SELECT stock FROM lpu.productos WHERE product_id = 'p001' FOR UPDATE")
            time.sleep(segundos)
            conn.execute("ROLLBACK")
        finally:
            conn.close()

    def transaccion_b():
        time.sleep(0.3)
        conn = pg.connect()
        try:
            inicio = time.perf_counter()
            conn.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            conn.execute("SELECT stock FROM lpu.productos WHERE product_id = 'p001' FOR UPDATE")
            tiempos["espera_b"] = round(time.perf_counter() - inicio, 2)
            conn.execute("ROLLBACK")
        finally:
            conn.close()

    hilos = [threading.Thread(target=transaccion_a), threading.Thread(target=transaccion_b)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    return {"candado_a_s": segundos, **tiempos}
