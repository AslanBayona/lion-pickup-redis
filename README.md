# Lion Pick Up — PostgreSQL + Redis Cloud

Aplicación de consola en Python para una plataforma universitaria de pedidos
*pick up*. Usa **dos bases de datos remotas**:

- **PostgreSQL** (relacional): negocios, usuarios, productos con existencia
  física, pedidos, líneas y kardex de inventario.
- **Redis Cloud** (NoSQL clave-valor): sesiones, carritos, apartados con
  expiración automática, ranking de ventas y copia rápida del catálogo.

**Autor:** Aslan Francisco Hernández Bayona — matrícula 549586
**Materia:** Base de datos avanzadas — Universidad Anáhuac Mayab
**Profesor:** Fernando de Jesús Martínez Chacón

El diseño (concurrencia, aislamiento, seguridad, respaldo, diccionario de
datos) está en [DISENO.md](DISENO.md).

---

## 1. Requerimientos

| Requisito | Versión |
|---|---|
| Python | 3.10 o superior |
| PostgreSQL | 14 o superior, accesible por red (Neon, Supabase, Azure, RDS o propio) |
| Cliente `psql`, `pg_dump`, `pg_restore` | misma versión mayor que el servidor o más nueva |
| Redis Cloud | plan gratuito (30 MB) |

## 2. Preparar las bases de datos

### 2.1 Redis Cloud

1. Crea una base en <https://redis.io/cloud/> (plan **Free 30MB**).
2. En **Data Access Control → Roles** crea tres roles con las reglas de
   [`redis/acl.txt`](redis/acl.txt) (la parte después de la contraseña) y en
   **Users** crea `lpu_admin`, `lpu_app` y `lpu_lectura` con su rol.
   En un Redis propio: `python redis/aplicar_acl.py`.
3. Copia el endpoint público a `REDIS_URL` usando el usuario `lpu_app`.

### 2.2 PostgreSQL

```powershell
# Variables con las contrasenas (o defínelas en .env y cárgalas)
$env:PG_ADMIN_PASSWORD="..."; $env:PG_APP_PASSWORD="..."; $env:PG_LECTURA_PASSWORD="..."
$SU = "postgresql://postgres@HOST:5432"   # superusuario / dueño del servidor

psql "$SU/postgres" -c "CREATE DATABASE lionpickup"
psql "$SU/lionpickup?sslmode=require" -f sql/01_esquema.sql
psql "$SU/lionpickup?sslmode=require" -v admin_pw="$env:PG_ADMIN_PASSWORD" -v app_pw="$env:PG_APP_PASSWORD" -v lectura_pw="$env:PG_LECTURA_PASSWORD" -f sql/02_usuarios_roles.sql
psql "$SU/lionpickup?sslmode=require" -f sql/03_datos_prueba.sql
```

Servidor propio: aplica [`sql/pg_hba_ejemplo.conf`](sql/pg_hba_ejemplo.conf)
(solo conexiones SSL con SCRAM).

## 3. Instalación

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # y llena las cadenas de conexión
```

`.env` está en `.gitignore`. Ningún archivo del repositorio contiene
contraseñas reales.

> **Windows con Control inteligente de aplicaciones**: si `import psycopg`
> falla con *"Una directiva de Control de aplicaciones bloqueó este archivo"*,
> agrega `C:\Program Files\PostgreSQL\<versión>\bin` al `PATH`; psycopg usa
> entonces la `libpq.dll` firmada de PostgreSQL.

## 4. Ejecución

```powershell
python seed.py --limpiar   # carga Redis desde PostgreSQL
python main.py             # menú
python respaldo.py         # respaldo de ambas bases
```

### Recorrido sugerido para el video

| Paso | Opción | Qué demuestra |
|---|---|---|
| 1 | `33` / `46` | Conexión remota a Redis Cloud y a PostgreSQL (servidor, usuario, SSL) |
| 2 | `1` Iniciar sesión `u001` | Usuario leído de PostgreSQL, sesión en Redis con TTL |
| 3 | `10` Agregar al carrito | `HINCRBY` + `EXPIRE` |
| 4 | `20` Crear apartado | Script Lua atómico: verifica y reserva stock |
| 5 | `40` Productos | Stock físico (PG) vs disponible (Redis) |
| 6 | `22` Liberar pedido | Transacción en PostgreSQL + ranking en Redis |
| 7 | `22` otra vez | Segunda liberación rechazada |
| 8 | `41` / `43` | Pedido, líneas y kardex en PostgreSQL |
| 9 | `9` Cambiar precio | Con `lpu_admin` funciona; con `PG_ADMIN_DSN` apuntando a `lpu_app` → *permission denied* |
| 10 | `50` / `51` / `52` | Concurrencia: 1 ganador por la última unidad; `FOR UPDATE` hace esperar |
| 11 | `24` Reconciliar | Devuelve el inventario de apartados vencidos |
| 12 | `44` | `EXPLAIN ANALYZE` usando `idx_pedidos_usuario_fecha` |
| 13 | `53` / `54` | Respaldo `pg_dump` + export de Redis |

Seguridad de Redis en vivo (con `redis-cli` o RedisInsight conectado como
`lpu_app`): `FLUSHALL` → `NOPERM`; `SET otra:clave 1` → `NOPERM`.

Restauración:

```powershell
python respaldo.py restaurar-postgres respaldos\postgres\lionpickup_AAAAMMDD_HHMMSS.dump
python respaldo.py restaurar-redis respaldos\redis\lpu_AAAAMMDD_HHMMSS.json.gz
```

## 5. Estructura

```
lion-pickup-redis/
├── main.py                 # Punto de entrada (menú)
├── seed.py                 # Carga Redis desde PostgreSQL
├── respaldo.py             # Respaldo / restauración de ambas bases
├── DISENO.md               # Documento de diseño
├── sql/
│   ├── 01_esquema.sql      # Tablas, PK/FK, CHECK, índices, vistas
│   ├── 02_usuarios_roles.sql
│   ├── 03_datos_prueba.sql
│   └── pg_hba_ejemplo.conf
├── redis/
│   ├── acl.txt             # Usuarios ACL (contraseñas por variable)
│   ├── aplicar_acl.py      # ACL SETUSER desde acl.txt
│   └── estructura.redis    # Tipos de clave con ejemplos
├── app/
│   ├── config.py  keys.py  db.py
│   ├── pg.py               # PostgreSQL: transacciones, FOR UPDATE, consultas
│   ├── orders.py           # Apartados con scripts Lua atómicos
│   ├── sync.py             # Reconciliación PostgreSQL -> Redis
│   ├── demo.py             # Demostraciones de concurrencia
│   ├── sessions.py  cart.py  catalog.py  analytics.py
│   └── cli.py
└── tests/smoke_test.py     # 57 verificaciones (ambas bases)
```

## 6. Pruebas automáticas

Necesita una base PostgreSQL **de prueba** cargada con los tres scripts
(la prueba escribe pedidos). Redis se simula en memoria con los ACL reales.

```powershell
$env:TEST_PG_DSN = "postgresql://lpu_app:...@HOST:5432/lionpickup_test?sslmode=require"
$env:TEST_PG_ADMIN_DSN = "postgresql://lpu_admin:...@HOST:5432/lionpickup_test?sslmode=require"
python tests/smoke_test.py
```

Cubre: ACL de Redis, sincronización, transacción de pedido e idempotencia,
ROLLBACK ante falta de stock, cancelación y reconciliación sin devoluciones
dobles, recuperación de liberaciones abandonadas, permisos de PostgreSQL,
concurrencia en ambas bases, uso de índices y respaldo/restauración de Redis.
