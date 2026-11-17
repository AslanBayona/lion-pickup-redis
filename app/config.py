"""Configuracion de la aplicacion.

Todas las credenciales se leen de variables de entorno (archivo .env).
Nunca se escriben credenciales dentro del codigo fuente.
"""

import os

from dotenv import load_dotenv

load_dotenv()

# --- Conexion ---------------------------------------------------------------
REDIS_URL = os.getenv("REDIS_URL")
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_USERNAME = os.getenv("REDIS_USERNAME", "default")
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD")

# --- Politicas de expiracion (segundos) -------------------------------------
SESSION_TTL = int(os.getenv("SESSION_TTL", "1800"))   # 30 minutos
CART_TTL = int(os.getenv("CART_TTL", "3600"))         # 1 hora
HOLD_TTL = int(os.getenv("HOLD_TTL", "900"))          # 15 minutos
