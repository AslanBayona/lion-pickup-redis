"""Apartados (holds) y pedidos liberados.

Regla de negocio de Lion Pick Up:
  - El apartado reserva el inventario y expira solo a los HOLD_TTL segundos.
  - Al liberar el pedido se escribe en PostgreSQL (transaccion) y despues se
    registra la venta en Redis (ranking + historial).
  - Si el apartado vence sin liberarse, el inventario se devuelve al
    reconciliar (ver reconcile_expired_holds).

Concurrencia: toda operacion que lee-y-luego-escribe se ejecuta como script
Lua. Redis ejecuta cada script de forma atomica (ningun otro comando se
intercala), asi que "verificar stock y descontarlo" o "verificar estado y
cambiarlo" no pueden partirse entre dos clientes. Ver DISENO.md.

Maquina de estados del apartado (campo 'estado' del hash):
    apartado --(release: claim)--> liberando --(PostgreSQL OK)--> [pedido]
       |                               '--(PostgreSQL falla)--> apartado
       '--(cancel)--> [borrado, stock devuelto]
       '--(TTL vence)--> [hash borrado] --(reconcile)--> [stock devuelto]
El Set lpu:holds funciona como "token": quien logra SREM del folio es el
unico proceso que puede devolver stock o registrar la venta de ese apartado.
"""

import json
import time

from . import cart, config, db, keys, pg

# Recupera liberaciones que se quedaron a medias (p. ej. el proceso murio
# entre el COMMIT de PostgreSQL y la escritura en Redis). Mayor que el
# statement_timeout de lpu_app (15 s) para no tocar una liberacion en curso.
LIBERANDO_ABANDONADO_S = 60

# --- Scripts Lua -------------------------------------------------------------

# KEYS: hold, hold_items, holds_index, cart, producto_1..producto_n
# ARGV: order_id, user_id, total, ttl, ahora, items_json, cantidad_1..cantidad_n
_LUA_CREAR = """
local n = #KEYS - 4
for i = 1, n do
  local stock = tonumber(redis.call('HGET', KEYS[4 + i], 'stock'))
  if stock == nil or stock < tonumber(ARGV[6 + i]) then
    return {0, KEYS[4 + i]}
  end
end
for i = 1, n do
  redis.call('HINCRBY', KEYS[4 + i], 'stock', -tonumber(ARGV[6 + i]))
end
redis.call('HSET', KEYS[1], 'order_id', ARGV[1], 'user_id', ARGV[2],
           'total', ARGV[3], 'estado', 'apartado', 'creado_en', ARGV[5],
           'items', ARGV[6])
redis.call('EXPIRE', KEYS[1], ARGV[4])
redis.call('SET', KEYS[2], ARGV[6])
redis.call('SADD', KEYS[3], ARGV[1])
redis.call('DEL', KEYS[4])
return {1, ''}
"""

# KEYS: hold    ARGV: ahora
# Solo un cliente puede pasar de 'apartado' a 'liberando'. PERSIST evita que
# el TTL borre el apartado mientras se escribe en PostgreSQL.
_LUA_RECLAMAR = """
if redis.call('HGET', KEYS[1], 'estado') ~= 'apartado' then return false end
redis.call('HSET', KEYS[1], 'estado', 'liberando', 'liberando_en', ARGV[1])
redis.call('PERSIST', KEYS[1])
return redis.call('HGETALL', KEYS[1])
"""

# KEYS: hold    ARGV: ttl
_LUA_REVERTIR = """
if redis.call('HGET', KEYS[1], 'estado') ~= 'liberando' then return 0 end
redis.call('HSET', KEYS[1], 'estado', 'apartado')
redis.call('HDEL', KEYS[1], 'liberando_en')
redis.call('EXPIRE', KEYS[1], ARGV[1])
return 1
"""

# KEYS: hold, hold_items, holds_index, order, user_orders, ranking
# ARGV: order_id, user_id, total, ahora, items_json, (product_id, cantidad)*
_LUA_FINALIZAR = """
if redis.call('SREM', KEYS[3], ARGV[1]) == 0 then return 0 end
redis.call('HSET', KEYS[4], 'order_id', ARGV[1], 'user_id', ARGV[2],
           'total', ARGV[3], 'estado', 'liberado', 'liberado_en', ARGV[4],
           'items', ARGV[5])
for i = 6, #ARGV, 2 do
  redis.call('ZINCRBY', KEYS[6], ARGV[i + 1], ARGV[i])
end
redis.call('LPUSH', KEYS[5], ARGV[1])
redis.call('LTRIM', KEYS[5], 0, 9)
redis.call('DEL', KEYS[1], KEYS[2])
return 1
"""

# KEYS: hold, hold_items, holds_index, producto_1..producto_n
# ARGV: order_id, modo ('cancelar' | 'vencido'), cantidad_1..cantidad_n
# 'cancelar' exige que el apartado siga en estado 'apartado'.
# 'vencido'  exige que el hash ya no exista (el TTL lo borro).
# En ambos, SREM es el candado: si dos procesos llegan a la vez, solo uno
# obtiene 1 y devuelve el inventario; el otro no hace nada.
_LUA_DEVOLVER = """
if ARGV[2] == 'cancelar' then
  if redis.call('HGET', KEYS[1], 'estado') ~= 'apartado' then return 0 end
else
  if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
end
if redis.call('SREM', KEYS[3], ARGV[1]) == 0 then return 0 end
for i = 4, #KEYS do
  redis.call('HINCRBY', KEYS[i], 'stock', tonumber(ARGV[i - 1]))
end
redis.call('DEL', KEYS[1], KEYS[2])
return 1
"""


def _script(codigo: str):
    """EVAL directo: los scripts son cortos y asi el ACL no necesita SCRIPT LOAD."""
    def ejecutar(keys, args):
        return db.get_client().eval(codigo, len(keys), *keys, *args)
    return ejecutar


# --- Operaciones -----------------------------------------------------------------

def create_hold(user_id: str) -> dict | None:
    """CREATE - convierte el carrito en un apartado con expiracion.

    Verificacion de stock + descuento + alta del apartado en un solo script
    Lua atomico: dos clientes que apartan la ultima unidad no pueden pasar
    ambos la verificacion.
    """
    cliente = db.get_client()
    carrito = cart.get_cart(user_id)
    if not carrito["lineas"]:
        return None

    folio = cliente.incr(keys.order_sequence())
    order_id = f"LPU{folio:05d}"
    items = [
        {"product_id": l["product_id"], "cantidad": l["cantidad"], "precio": l["precio"]}
        for l in carrito["lineas"]
    ]
    ok, clave_sin_stock = _script(_LUA_CREAR)(
        keys=[keys.hold(order_id), keys.hold_items(order_id), keys.holds_index(),
              keys.cart(user_id)] + [keys.product(i["product_id"]) for i in items],
        args=[order_id, user_id, carrito["total"], config.HOLD_TTL, int(time.time()),
              json.dumps(items)] + [i["cantidad"] for i in items],
    )
    if not ok:
        # El folio queda sin usar: se aceptan huecos en la secuencia.
        nombre = next(l["nombre"] for l in carrito["lineas"]
                      if keys.product(l["product_id"]) == clave_sin_stock)
        return {"error": f"Sin inventario suficiente de {nombre}"}

    return {"order_id": order_id, "total": carrito["total"], "expira_en": config.HOLD_TTL}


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


def _finalizar(order_id: str, datos: dict) -> bool:
    items = json.loads(datos["items"])
    pares = [v for i in items for v in (i["product_id"], i["cantidad"])]
    return bool(_script(_LUA_FINALIZAR)(
        keys=[keys.hold(order_id), keys.hold_items(order_id), keys.holds_index(),
              keys.order(order_id), keys.user_orders(datos["user_id"]),
              keys.ranking_products()],
        args=[order_id, datos["user_id"], datos["total"], int(time.time()), datos["items"]] + pares,
    ))


def _revertir(order_id: str) -> None:
    _script(_LUA_REVERTIR)(keys=[keys.hold(order_id)], args=[config.HOLD_TTL])


def release_hold(order_id: str) -> dict | None:
    """UPDATE - libera el apartado: queda como pedido confirmado.

    1. Redis (Lua): 'apartado' -> 'liberando'. Un segundo intento sobre el
       mismo folio recibe None: no hay doble liberacion.
    2. PostgreSQL: pedido + lineas + stock + kardex en una transaccion.
    3. Redis (Lua): ranking, historial y borrado del apartado.
    Si falla el paso 2 el apartado regresa a 'apartado' y se propaga el error.
    """
    crudo = _script(_LUA_RECLAMAR)(keys=[keys.hold(order_id)], args=[int(time.time())])
    if not crudo:
        return None
    datos = dict(zip(crudo[::2], crudo[1::2]))

    try:
        pg.crear_pedido(order_id, datos["user_id"], json.loads(datos["items"]))
    except Exception:
        _revertir(order_id)
        raise

    _finalizar(order_id, datos)
    return {"order_id": order_id, "estado": "liberado", "total": float(datos["total"])}


def _devolver(order_id: str, modo: str) -> bool:
    cliente = db.get_client()
    crudo = cliente.get(keys.hold_items(order_id))
    if crudo is None:
        return False
    items = json.loads(crudo)  # inmutable desde que se creo el apartado
    return bool(_script(_LUA_DEVOLVER)(
        keys=[keys.hold(order_id), keys.hold_items(order_id), keys.holds_index()]
             + [keys.product(i["product_id"]) for i in items],
        args=[order_id, modo] + [i["cantidad"] for i in items],
    ))


def cancel_hold(order_id: str) -> bool:
    """DELETE - cancela el apartado y devuelve el inventario reservado.

    Atomico e idempotente: cancelar dos veces, o cancelar mientras otro
    proceso libera, devuelve el stock a lo mas una vez.
    """
    return _devolver(order_id, "cancelar")


def reconcile_expired_holds() -> list[str]:
    """CONSULTA ESPECIALIZADA - devuelve el inventario de apartados vencidos.

    El Set lpu:holds guarda los folios pendientes; el hash del apartado
    desaparece solo cuando vence su TTL. Si un folio sigue en el Set pero
    su hash ya no existe, el apartado expiro: se devuelve su reserva usando
    la copia lpu:hold:{id}:items. Seguro con varios procesos a la vez.

    Tambien recupera liberaciones abandonadas en estado 'liberando'.
    """
    cliente = db.get_client()
    vencidos = []
    ahora = int(time.time())
    for order_id in list(cliente.smembers(keys.holds_index())):
        estado, liberando_en = cliente.hmget(keys.hold(order_id), "estado", "liberando_en")
        if estado is None:
            if cliente.exists(keys.hold_items(order_id)):
                if _devolver(order_id, "vencido"):
                    vencidos.append(order_id)
            else:
                cliente.srem(keys.holds_index(), order_id)  # folio huerfano sin items
        elif estado == "liberando" and ahora - int(liberando_en or 0) > LIBERANDO_ABANDONADO_S:
            if pg.pedido_existe(order_id):
                _finalizar(order_id, cliente.hgetall(keys.hold(order_id)))
            else:
                _revertir(order_id)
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
