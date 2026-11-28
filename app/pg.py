"""Capa relacional: PostgreSQL (datos permanentes).

Transacciones explicitas (BEGIN / COMMIT / ROLLBACK) y bloqueo pesimista
con SELECT ... FOR UPDATE para que dos procesos no vendan la misma unidad.

Nivel de aislamiento: READ COMMITTED (declarado en cada BEGIN).
  - Con FOR UPDATE, la segunda transaccion espera el candado de la fila y,
    al obtenerlo, relee la version ya confirmada del stock. Eso basta para
    impedir la sobreventa sin los reintentos por "serialization failure"
    que exigirian REPEATABLE READ o SERIALIZABLE.
  - Los reportes usan REPEATABLE READ READ ONLY: una foto consistente de
    varias tablas sin bloquear a los escritores.
"""

from contextlib import contextmanager

import psycopg

from . import config

READ_COMMITTED = "READ COMMITTED"
REPEATABLE_READ = "REPEATABLE READ"

_conns: dict[str, psycopg.Connection] = {}


class StockInsuficiente(Exception):
    """La existencia fisica no alcanza para el pedido."""


def _dsn(rol: str) -> str:
    dsn = {"app": config.PG_DSN, "admin": config.PG_ADMIN_DSN,
           "lectura": config.PG_LECTURA_DSN}[rol]
    if not dsn:
        raise RuntimeError(f"Falta la cadena de conexion de PostgreSQL para el rol '{rol}' en .env")
    return dsn


def connect(rol: str = "app") -> psycopg.Connection:
    """Conexion nueva. autocommit=True para que BEGIN/COMMIT sean explicitos."""
    return psycopg.connect(
        _dsn(rol), autocommit=True, connect_timeout=10,
        application_name=f"lion-pickup-{rol}",
    )


def get_conn(rol: str = "app") -> psycopg.Connection:
    """Conexion reutilizable por rol (una por proceso)."""
    conn = _conns.get(rol)
    if conn is None or conn.closed:
        conn = _conns[rol] = connect(rol)
    return conn


@contextmanager
def transaccion(conn: psycopg.Connection, nivel: str = READ_COMMITTED, solo_lectura: bool = False):
    """BEGIN con nivel declarado; COMMIT si todo sale bien, ROLLBACK si no."""
    assert nivel in (READ_COMMITTED, REPEATABLE_READ)
    conn.execute(f"BEGIN ISOLATION LEVEL {nivel}{' READ ONLY' if solo_lectura else ''}")
    try:
        with conn.cursor() as cur:
            yield cur
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


# --- Escrituras transaccionales ----------------------------------------------

def crear_pedido(folio: str, user_id: str, items: list[dict], conn=None) -> int:
    """Pedido + lineas + descuento de stock + kardex en UNA transaccion.

    items: [{"product_id", "cantidad", "precio"}]. Idempotente por folio:
    si el pedido ya existe (reintento tras una caida) devuelve su id.
    """
    conn = conn or get_conn()
    ids = sorted({i["product_id"] for i in items})
    with transaccion(conn) as cur:
        cur.execute("SELECT pedido_id FROM lpu.pedidos WHERE folio = %s", (folio,))
        existente = cur.fetchone()
        if existente:
            return existente[0]

        # Candado de fila en orden fijo de product_id: evita interbloqueos
        # (deadlocks) entre dos pedidos que comparten productos.
        cur.execute(
            "SELECT product_id, stock FROM lpu.productos "
            "WHERE product_id = ANY(%s) ORDER BY product_id FOR UPDATE",
            (ids,),
        )
        stock = dict(cur.fetchall())
        for item in items:
            if stock.get(item["product_id"], -1) < item["cantidad"]:
                raise StockInsuficiente(
                    f"{item['product_id']}: hay {stock.get(item['product_id'], 0)}, "
                    f"se piden {item['cantidad']}"
                )

        total = round(sum(i["cantidad"] * float(i["precio"]) for i in items), 2)
        cur.execute(
            "INSERT INTO lpu.pedidos (folio, user_id, total) VALUES (%s, %s, %s) "
            "RETURNING pedido_id",
            (folio, user_id, total),
        )
        pedido_id = cur.fetchone()[0]
        cur.executemany(
            "INSERT INTO lpu.pedido_lineas (pedido_id, product_id, cantidad, precio_unitario) "
            "VALUES (%s, %s, %s, %s)",
            [(pedido_id, i["product_id"], i["cantidad"], i["precio"]) for i in items],
        )
        cur.executemany(
            "UPDATE lpu.productos SET stock = stock - %s WHERE product_id = %s",
            [(i["cantidad"], i["product_id"]) for i in items],
        )
        cur.executemany(
            "INSERT INTO lpu.movimientos_inventario (product_id, tipo, cantidad, pedido_id) "
            "VALUES (%s, 'venta', %s, %s)",
            [(i["product_id"], -i["cantidad"], pedido_id) for i in items],
        )
    return pedido_id


def reabastecer(product_id: str, cantidad: int, conn=None) -> int:
    """Reabasto o ajuste (+/-) con kardex. Requiere rol_admin."""
    conn = conn or get_conn("admin")
    with transaccion(conn) as cur:
        cur.execute(
            "SELECT stock FROM lpu.productos WHERE product_id = %s FOR UPDATE", (product_id,)
        )
        fila = cur.fetchone()
        if fila is None:
            raise LookupError(f"No existe el producto {product_id}")
        if fila[0] + cantidad < 0:
            raise StockInsuficiente(f"{product_id}: hay {fila[0]}, no se pueden quitar {-cantidad}")
        cur.execute(
            "UPDATE lpu.productos SET stock = stock + %s WHERE product_id = %s RETURNING stock",
            (cantidad, product_id),
        )
        nuevo = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO lpu.movimientos_inventario (product_id, tipo, cantidad) VALUES (%s, %s, %s)",
            (product_id, "reabasto" if cantidad > 0 else "ajuste", cantidad),
        )
    return nuevo


def guardar_producto(product_id, business_id, nombre, precio, stock, conn=None) -> None:
    """Alta o actualizacion de producto (UPSERT). Requiere rol_admin."""
    conn = conn or get_conn("admin")
    with transaccion(conn) as cur:
        cur.execute(
            "INSERT INTO lpu.productos (product_id, business_id, nombre, precio, stock) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (product_id) DO UPDATE SET business_id = EXCLUDED.business_id, "
            "nombre = EXCLUDED.nombre, precio = EXCLUDED.precio",
            (product_id, business_id, nombre, precio, stock),
        )


def cambiar_precio(product_id: str, precio: float, conn=None) -> bool:
    """UPDATE de precio. Requiere rol_admin (rol_cliente no puede)."""
    conn = conn or get_conn("admin")
    with transaccion(conn) as cur:
        cur.execute("UPDATE lpu.productos SET precio = %s WHERE product_id = %s", (precio, product_id))
        return cur.rowcount == 1


def desactivar_producto(product_id: str, conn=None) -> bool:
    """Baja logica: el producto tiene historial de ventas (FK RESTRICT)."""
    conn = conn or get_conn("admin")
    with transaccion(conn) as cur:
        cur.execute("UPDATE lpu.productos SET activo = FALSE WHERE product_id = %s", (product_id,))
        return cur.rowcount == 1


def get_producto(product_id: str) -> dict | None:
    filas = _consulta(
        "SELECT product_id, business_id, nombre, precio, stock FROM lpu.productos "
        "WHERE product_id = %s", (product_id,)
    )
    return filas[0] if filas else None


# --- Consultas ------------------------------------------------------------------

def _consulta(sql: str, params=(), rol: str = "app") -> list[dict]:
    conn = get_conn(rol)
    with transaccion(conn, REPEATABLE_READ, solo_lectura=True) as cur:
        cur.execute(sql, params)
        columnas = [c.name for c in cur.description]
        return [dict(zip(columnas, fila)) for fila in cur.fetchall()]


def get_usuario(user_id: str) -> dict | None:
    filas = _consulta(
        "SELECT user_id, nombre, rol FROM lpu.usuarios WHERE user_id = %s AND activo", (user_id,)
    )
    return filas[0] if filas else None


def pedido_existe(folio: str) -> bool:
    return bool(_consulta("SELECT 1 FROM lpu.pedidos WHERE folio = %s", (folio,)))


def productos() -> list[dict]:
    return _consulta(
        "SELECT p.product_id, p.business_id, p.nombre, p.precio, p.stock "
        "FROM lpu.productos p WHERE p.activo ORDER BY p.product_id"
    )


def negocios() -> list[dict]:
    return _consulta("SELECT business_id, nombre, tipo, verificado FROM lpu.negocios ORDER BY 1")


def pedidos_usuario(user_id: str, limite: int = 10) -> list[dict]:
    """Usa idx_pedidos_usuario_fecha (user_id, creado_en DESC)."""
    return _consulta(
        "SELECT folio, total, estado, creado_en FROM lpu.pedidos "
        "WHERE user_id = %s ORDER BY creado_en DESC LIMIT %s",
        (user_id, limite),
    )


def detalle_pedido(folio: str) -> list[dict]:
    return _consulta(
        "SELECT product_id, producto, cantidad, precio_unitario, importe "
        "FROM lpu.v_pedidos_detalle WHERE folio = %s ORDER BY product_id",
        (folio,),
    )


def ventas_por_negocio() -> list[dict]:
    return _consulta("SELECT * FROM lpu.v_ventas_por_negocio ORDER BY ingresos DESC")


def unidades_vendidas() -> dict[str, int]:
    """Ventas por producto (reconstruye el ranking de Redis). Usa idx_lineas_producto."""
    filas = _consulta(
        "SELECT l.product_id, SUM(l.cantidad) AS unidades FROM lpu.pedido_lineas l "
        "JOIN lpu.pedidos p USING (pedido_id) WHERE p.estado <> 'cancelado' GROUP BY l.product_id"
    )
    return {f["product_id"]: int(f["unidades"]) for f in filas}


def max_folio() -> int:
    filas = _consulta(
        "SELECT COALESCE(MAX(substring(folio FROM 4)::int), 0) AS n FROM lpu.pedidos "
        "WHERE folio ~ '^LPU[0-9]+$'"
    )
    return filas[0]["n"]


def kardex(product_id: str, limite: int = 10) -> list[dict]:
    return _consulta(
        "SELECT tipo, cantidad, pedido_id, usuario_bd, creado_en FROM lpu.movimientos_inventario "
        "WHERE product_id = %s ORDER BY creado_en DESC LIMIT %s",
        (product_id, limite),
    )


def explain(sql: str, params=(), sin_seqscan: bool = False) -> list[str]:
    """Plan de ejecucion real (para demostrar el uso de indices).

    Con pocos datos de prueba el planificador prefiere leer la tabla completa;
    sin_seqscan lo desalienta (solo en esta transaccion) para mostrar que el
    indice existe y es utilizable.
    """
    conn = get_conn()
    with transaccion(conn, REPEATABLE_READ, solo_lectura=True) as cur:
        if sin_seqscan:
            cur.execute("SET LOCAL enable_seqscan = off")
        cur.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql, params)
        return [fila[0] for fila in cur.fetchall()]


def server_info() -> dict:
    fila = _consulta(
        "SELECT version() AS version, current_user AS usuario, current_database() AS base, "
        "inet_server_addr()::text AS servidor, inet_server_port() AS puerto, "
        "current_setting('default_transaction_isolation') AS aislamiento, "
        "COALESCE((SELECT ssl::text FROM pg_stat_ssl WHERE pid = pg_backend_pid()), 'false') AS ssl"
    )[0]
    return fila
