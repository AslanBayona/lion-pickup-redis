"""Conexion unica (singleton) al servicio de Redis en la nube."""

import redis

from . import config

_client = None


def get_client() -> "redis.Redis":
    """Devuelve el cliente de Redis, creandolo la primera vez.

    Se usa decode_responses=True para recibir str en lugar de bytes.
    """
    global _client
    if _client is None:
        if config.REDIS_URL:
            _client = redis.Redis.from_url(
                config.REDIS_URL,
                decode_responses=True,
                socket_timeout=5,
            )
        else:
            _client = redis.Redis(
                host=config.REDIS_HOST,
                port=config.REDIS_PORT,
                username=config.REDIS_USERNAME,
                password=config.REDIS_PASSWORD,
                decode_responses=True,
                socket_timeout=5,
            )
    return _client


def set_client(client) -> None:
    """Inyecta un cliente alterno. Lo usan las pruebas automaticas."""
    global _client
    _client = client


def ping() -> bool:
    """Comprueba que la instancia en la nube responde."""
    return bool(get_client().ping())


def server_info() -> dict:
    """Datos del servidor remoto, utiles para la demostracion en vivo."""
    info = get_client().info()
    return {
        "version": info.get("redis_version"),
        "modo": info.get("redis_mode"),
        "clientes_conectados": info.get("connected_clients"),
        "memoria_usada": info.get("used_memory_human"),
    }
