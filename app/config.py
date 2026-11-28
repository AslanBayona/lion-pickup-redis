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

# --- PostgreSQL (una cadena por rol; minimo privilegio) ---------------------
# Formato: postgresql://usuario:password@host:5432/lionpickup?sslmode=require
PG_DSN = os.getenv("PG_DSN")                  # lpu_app     (rol_cliente)
PG_ADMIN_DSN = os.getenv("PG_ADMIN_DSN")      # lpu_admin   (rol_admin)
PG_LECTURA_DSN = os.getenv("PG_LECTURA_DSN")  # lpu_lectura (rol_lectura, respaldos)

# --- Respaldos ----------------------------------------------------------------
BACKUP_DIR = os.getenv("BACKUP_DIR", "respaldos")
BACKUP_RETENTION = int(os.getenv("BACKUP_RETENTION", "7"))  # respaldos que se conservan
PG_BIN = os.getenv("PG_BIN", "")  # carpeta de pg_dump/pg_restore si no esta en PATH

# --- Politicas de expiracion (segundos) -------------------------------------
SESSION_TTL = int(os.getenv("SESSION_TTL", "1800"))   # 30 minutos
CART_TTL = int(os.getenv("CART_TTL", "3600"))         # 1 hora
HOLD_TTL = int(os.getenv("HOLD_TTL", "900"))          # 15 minutos
