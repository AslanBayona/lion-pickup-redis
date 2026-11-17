"""Sesiones de usuario con expiracion automatica (TTL).

Este es el caso de uso central del modelo clave-valor: la sesion es un dato
efimero, de lectura muy frecuente y acceso directo por token.
"""

import time
import uuid

from . import config, db, keys


def login(user_id: str, nombre: str, rol: str = "usuario") -> str:
    """CREATE - abre una sesion y devuelve el token.

    Comandos: HSET + EXPIRE + SADD (en un pipeline atomico).
    """
    token = uuid.uuid4().hex
    cliente = db.get_client()

    pipe = cliente.pipeline()
    pipe.hset(
        keys.session(token),
        mapping={
            "user_id": user_id,
            "nombre": nombre,
            "rol": rol,
            "login_at": int(time.time()),
        },
    )
    pipe.expire(keys.session(token), config.SESSION_TTL)
    pipe.sadd(keys.user_sessions(user_id), token)
    pipe.expire(keys.user_sessions(user_id), config.SESSION_TTL)
    pipe.execute()

    return token


def get_session(token: str) -> dict | None:
    """READ - recupera la sesion y su tiempo de vida restante.

    Comandos: HGETALL + TTL.
    """
    cliente = db.get_client()
    datos = cliente.hgetall(keys.session(token))
    if not datos:
        return None
    datos["ttl_restante"] = cliente.ttl(keys.session(token))
    return datos


def renew(token: str) -> bool:
    """UPDATE - renueva la ventana de la sesion (sliding expiration).

    Comando: EXPIRE sobre una clave existente.
    """
    cliente = db.get_client()
    if not cliente.exists(keys.session(token)):
        return False
    return bool(cliente.expire(keys.session(token), config.SESSION_TTL))


def touch_role(token: str, rol: str) -> bool:
    """UPDATE - cambia un campo del hash sin reescribir la sesion completa.

    Comando: HSET sobre un campo puntual.
    """
    cliente = db.get_client()
    if not cliente.exists(keys.session(token)):
        return False
    cliente.hset(keys.session(token), "rol", rol)
    return True


def logout(token: str) -> bool:
    """DELETE - cierra la sesion de inmediato.

    Comandos: SREM + DEL.
    """
    cliente = db.get_client()
    datos = cliente.hgetall(keys.session(token))
    if not datos:
        return False
    cliente.srem(keys.user_sessions(datos["user_id"]), token)
    return bool(cliente.delete(keys.session(token)))


def active_sessions() -> list[dict]:
    """CONSULTA ESPECIALIZADA - recorre el namespace de sesiones con SCAN.

    Se usa SCAN y no KEYS porque KEYS bloquea el servidor: SCAN itera en
    lotes y es la practica recomendada en produccion.
    """
    cliente = db.get_client()
    resultado = []
    for clave in cliente.scan_iter(match=keys.session_pattern(), count=100):
        datos = cliente.hgetall(clave)
        if datos:
            datos["token"] = clave.split(":")[-1]
            datos["ttl_restante"] = cliente.ttl(clave)
            resultado.append(datos)
    return resultado
