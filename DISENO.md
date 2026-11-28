# Lion Pick Up — Documento de diseño

**Autor:** Aslan Francisco Hernández Bayona — matrícula 549586
**Materia:** Base de datos avanzadas — Universidad Anáhuac Mayab
**Profesor:** Fernando de Jesús Martínez Chacón

Este documento es la base del PDF de "Documentación y diseño". Cada sección
corresponde a un punto pedido en el documento de la materia.

---

## 1. Contexto, reglas de negocio y necesidades de información

Lion Pick Up es una plataforma universitaria de pedidos *pick up*: los
negocios del campus (cafetería, puestos temporales, emprendimientos de
alumnos) publican productos; el alumno arma un carrito, **aparta** el
pedido y pasa a recogerlo.

Reglas de negocio:

1. Un apartado reserva el inventario durante 15 minutos (`HOLD_TTL`). Si no se
   libera, el inventario regresa al disponible.
2. Nunca se vende más de lo que existe: el stock físico no puede ser negativo.
3. Liberar un pedido es definitivo: queda registrado con folio único, sus
   líneas, el precio pactado al apartar y el movimiento de inventario.
4. Un apartado se libera **o** se cancela **o** vence, una sola vez.
5. Solo el administrador cambia precios y reabastece. La aplicación de venta
   solo puede descontar stock.
6. Las sesiones duran 30 minutos y los carritos 1 hora sin actividad.

Necesidades de información: menú por negocio, stock disponible en tiempo
real, historial de pedidos del alumno, ventas por negocio, productos más
vendidos, inventario bajo y kardex (historia de movimientos) de cada producto.

## 2. Tecnología

| Componente | Tecnología | Descarga / manual |
|---|---|---|
| Base relacional | PostgreSQL 14+ (probado en 18.6) | <https://www.postgresql.org/download/> · <https://www.postgresql.org/docs/current/> |
| Base no relacional | Redis Cloud (Redis 8.8, clave-valor) | <https://redis.io/cloud/> · <https://redis.io/docs/latest/> |
| Lenguaje | Python 3.10+ (probado en 3.14) | <https://www.python.org/downloads/> · <https://docs.python.org/3/> |
| Driver PostgreSQL | psycopg 3 | <https://www.psycopg.org/psycopg3/docs/> |
| Driver Redis | redis-py 5 | <https://redis.readthedocs.io/> |
| Respaldo PostgreSQL | pg_dump / pg_restore | <https://www.postgresql.org/docs/current/app-pgdump.html> |
| Pruebas | fakeredis + lupa (Lua) | <https://fakeredis.readthedocs.io/> |

### Reparto de datos entre las dos bases

| Dato | Dónde | Por qué |
|---|---|---|
| Negocios, usuarios, productos (stock físico) | PostgreSQL | Permanentes, con integridad referencial y restricciones |
| Pedidos, líneas, kardex | PostgreSQL | Registro contable: transacciones ACID |
| Sesiones, carritos | Redis | Efímeros, expiran solos (TTL), lectura constante |
| Apartados | Redis | Viven 15 min, reserva en milisegundos en hora pico |
| Ranking de ventas | Redis | Sorted Set: `ZINCRBY` O(log n) y top-N inmediato |
| Copia del catálogo y stock **disponible** | Redis | Lectura rápida del menú sin cargar PostgreSQL |

### ¿Por qué no se sincronizan en tiempo real?

Las dos bases guardan **dos cantidades distintas**:

```
stock_redis (disponible) = stock_postgres (físico) − unidades en apartados vivos
```

Apartar descuenta solo en Redis; vencer o cancelar devuelve solo en Redis.
PostgreSQL se toca únicamente cuando hay una venta real (liberación). Así la
reserva, la operación más frecuente, no paga el costo de una transacción
relacional, y PostgreSQL solo registra hechos definitivos.

**Reconciliación** (`app/sync.py::sync_from_postgres`, opción 45 del menú y
`python seed.py`): recalcula la copia de Redis desde PostgreSQL restando lo
apartado, reconstruye el ranking con `SUM(cantidad)` de `pedido_lineas` y
sube el contador de folios al máximo guardado. Se ejecuta al cargar la base,
cuando el administrador cambia el catálogo y ante cualquier sospecha de
divergencia. `reconcile_expired_holds` (opción 24) completa o revierte
liberaciones que se quedaron a medias.

## 3. Diseño de la base relacional

Esquema `lpu` (`sql/01_esquema.sql`):

```
negocios 1───< productos 1───< pedido_lineas >───1 pedidos >───1 usuarios
                   1                                   1
                   └──────< movimientos_inventario >───┘ (pedido_id opcional)
```

- **Llaves**: PK en cada tabla; `pedidos.folio` UNIQUE (folio de Redis);
  `pedido_lineas` con PK compuesta `(pedido_id, product_id)`.
- **CHECK**: `precio > 0`, `stock >= 0`, `cantidad > 0`, `total >= 0`,
  `tipo`/`rol`/`estado` en listas cerradas, correo con `@`, una venta en el
  kardex exige `pedido_id`.
- **Vistas**: `v_ventas_por_negocio`, `v_pedidos_detalle`.
- **Trigger**: `actualizado_en` de productos se mantiene solo.

### Cómo el diseño mitiga los errores de concurrencia (PostgreSQL)

`app/pg.py::crear_pedido` corre en **una transacción explícita**:

```sql
BEGIN ISOLATION LEVEL READ COMMITTED;
SELECT pedido_id FROM lpu.pedidos WHERE folio = $1;                -- idempotencia
SELECT product_id, stock FROM lpu.productos
 WHERE product_id = ANY($2) ORDER BY product_id FOR UPDATE;        -- candado de fila
-- si algún stock < cantidad  ->  ROLLBACK (StockInsuficiente)
INSERT INTO lpu.pedidos ...; INSERT INTO lpu.pedido_lineas ...;
UPDATE lpu.productos SET stock = stock - $n ...;
INSERT INTO lpu.movimientos_inventario ...;
COMMIT;
```

| Problema | Mitigación |
|---|---|
| Sobreventa (dos procesos ven stock=1) | `SELECT ... FOR UPDATE`: el segundo espera el candado y relee el stock ya confirmado (0) |
| Interbloqueo (deadlock) entre pedidos con los mismos productos | Candados siempre en orden de `product_id` |
| Pedido duplicado por reintento | `folio` UNIQUE + verificación al inicio de la transacción |
| Falla a mitad (líneas sin pedido, stock sin kardex) | Todo en una transacción: `ROLLBACK` deja la base como estaba |
| Error de lógica en la app | `CHECK (stock >= 0)` rechaza el `UPDATE` aunque el código falle |
| Bloqueos eternos | `lock_timeout=5s`, `statement_timeout=15s`, `idle_in_transaction_session_timeout=30s` en `lpu_app` |

**Nivel de aislamiento declarado: READ COMMITTED** para escrituras. Con
`FOR UPDATE`, la transacción que espera vuelve a leer la fila ya confirmada,
lo que basta para evitar la sobreventa. `REPEATABLE READ` o `SERIALIZABLE`
también la evitarían, pero abortando la segunda transacción con
*serialization failure* y obligando a reintentar; con READ COMMITTED la
segunda simplemente espera y responde "sin stock". Los **reportes** usan
`REPEATABLE READ READ ONLY`: una foto consistente de varias tablas sin
bloquear a quien escribe.

Demostración (menú 51 y 52, `tests/smoke_test.py` sección 9): 6 transacciones
simultáneas por la última unidad → 1 vendida, stock final 0; la transacción
B espera los ~3 s que A retiene el candado.

## 4. Diseño de la base no relacional (Redis)

Ver `redis/estructura.redis` y la tabla de claves del README.

### Cómo el diseño mitiga los errores de concurrencia (Redis)

**Decisión: scripts Lua** (`EVAL`) en lugar de `WATCH`/`MULTI`/`EXEC`.

Redis ejecuta cada script completo sin intercalar comandos de otros
clientes. "Verificar y luego escribir" queda en una sola operación atómica.
Se eligió sobre `WATCH` porque:

- `WATCH` es optimista: si otro cliente toca una clave vigilada el `EXEC`
  falla y hay que reintentar en un ciclo; en hora pico, con muchos alumnos
  sobre el mismo producto, los reintentos se multiplican. Lua no reintenta.
- Lua es un solo viaje de red; `WATCH` + lecturas + `MULTI/EXEC` son varios
  hacia un servidor remoto.
- La lógica (comparar estado, devolver N productos) es más legible en un
  script que en un ciclo de reintento.

| Defecto original | Corrección |
|---|---|
| `create_hold` leía stock y luego descontaba: dos clientes podían pasar la verificación | `_LUA_CREAR` verifica **todas** las líneas y descuenta en el mismo script; si una falla no descuenta nada |
| `reconcile_expired_holds` solo quitaba el folio del Set; el stock reservado se perdía | Al apartar se guarda `lpu:hold:{id}:items` **sin TTL**. Al vencer el hash, `_LUA_DEVOLVER` devuelve el stock desde esa copia |
| Dos reconciliadores simultáneos devolverían el stock dos veces | `SREM lpu:holds folio` dentro del script es el candado: solo quien obtiene `1` devuelve |
| `release_hold` y `cancel_hold` podían ejecutarse dos veces sobre el mismo apartado | Marcador de estado: `_LUA_RECLAMAR` pasa `apartado → liberando` una sola vez; cancelar exige `estado = apartado`; registrar la venta (`_LUA_FINALIZAR`) también exige ganar el `SREM` |
| El TTL podía borrar el apartado mientras se escribía en PostgreSQL | `PERSIST` al reclamar; si PostgreSQL falla, `_LUA_REVERTIR` regresa a `apartado` y restablece el TTL |
| Caída entre el COMMIT de PostgreSQL y la escritura en Redis | La reconciliación detecta `liberando` con más de 60 s: si el folio existe en PostgreSQL completa la venta; si no, revierte |

Máquina de estados del apartado:

```
apartado ──reclamar──> liberando ──COMMIT PG──> [pedido: lpu:order + ranking]
   │                      └──falla PG──> apartado (TTL restablecido)
   ├──cancelar──> [borrado, stock devuelto]
   └──TTL vence──> [hash borrado] ──reconciliar──> [stock devuelto]
```

Demostración (menú 50, pruebas sección 6 y 9): 12 clientes apartan la última
unidad → 1 apartado, stock 0; dos cancelaciones simultáneas → 1 devolución.

Los scripts declaran todas sus claves en `KEYS`. La instancia de Redis Cloud
corre en modo `standalone`; en un clúster habría que agrupar las claves con
*hash tags* para que caigan en el mismo slot.

## 5. Seguridad

### PostgreSQL (`sql/02_usuarios_roles.sql`)

| Usuario | Rol | Puede |
|---|---|---|
| `lpu_admin` | `rol_admin` | SELECT/INSERT/UPDATE/DELETE en `lpu` (catálogo, precios, reabasto) |
| `lpu_app` | `rol_cliente` | Leer catálogo y pedidos; INSERT en pedidos, líneas y kardex; **UPDATE solo de la columna `stock`** |
| `lpu_lectura` | `rol_lectura` | SELECT (reportes y `pg_dump`); sesión `read_only` por omisión |

- `REVOKE ALL ... FROM PUBLIC` en base, esquema, tablas y funciones.
- Contraseñas SCRAM-SHA-256, pasadas a psql con `-v` desde el entorno: nunca
  en el repositorio.
- `CONNECTION LIMIT` por usuario y tiempos máximos de candado y sentencia.
- `pg_hba.conf` (`sql/pg_hba_ejemplo.conf`): solo `hostssl` + `scram-sha-256`;
  las conexiones sin cifrar se rechazan.
- La aplicación usa la cadena de cada rol según la operación: vender con
  `lpu_app`, administrar el catálogo con `lpu_admin`, respaldar con
  `lpu_lectura`. Prueba: `lpu_app` intentando cambiar un precio recibe
  `permission denied for table productos`.

### Redis (`redis/acl.txt`)

| Usuario | Claves | Comandos |
|---|---|---|
| `lpu_admin` | todas | todos |
| `lpu_app` | `~lpu:*` | solo los que usa el código (sin `FLUSHALL`, `KEYS`, `CONFIG`, `ACL`, `DEBUG`) |
| `lpu_lectura` | `~lpu:*` | solo lectura (`SCAN`, `TYPE`, `PTTL`, `GET`, `HGETALL`, ...) |
| `default` | — | deshabilitado |

Aplicación: `python redis/aplicar_acl.py` (ejecuta `ACL SETUSER` con las
contraseñas del entorno) en un Redis propio, o el panel *Data Access
Control* en Redis Cloud. La prueba automática corre **todo** el flujo como
`lpu_app`, así se comprueba que la lista de comandos basta, y verifica que
`FLUSHALL`, `KEYS`, escribir fuera de `lpu:*` y escribir como `lpu_lectura`
son rechazados.

## 6. Conexión remota

- **Redis**: endpoint público de Redis Cloud (`REDIS_URL`), nunca
  `localhost`. Con `rediss://` el tráfico va cifrado con TLS (según el plan).
  Menú 33 muestra versión, modo y memoria del servidor remoto.
- **PostgreSQL**: cualquier servidor accesible por red (Neon, Supabase, Azure
  Database for PostgreSQL, AWS RDS o un servidor propio con
  `listen_addresses='*'`). La cadena incluye `sslmode=require`; menú 46
  muestra servidor, puerto, usuario, nivel de aislamiento y si la sesión
  usa SSL. `connect_timeout=10` evita que la app se cuelgue si la red falla.
- Credenciales solo en `.env` (ignorado por git).

## 7. Diseño y justificación del respaldo remoto

| | PostgreSQL | Redis |
|---|---|---|
| Herramienta | `pg_dump -Fc` (formato custom, comprimido) | Export lógico `SCAN` + lectura por tipo + `PTTL` → JSON.gz |
| Usuario | `lpu_lectura` (no puede modificar nada) | `lpu_lectura` |
| Verificación | `pg_restore --list` tras cada respaldo | Conteo de claves; la prueba restaura y compara |
| Restauración | `pg_restore --clean --if-exists --single-transaction` | Pipeline MULTI/EXEC con TTL restante |
| Retención | últimos `BACKUP_RETENTION` (7) | igual |
| Respaldo del proveedor | PITR / snapshots del servicio administrado | Backups programados de Redis Cloud (S3/GCS/FTP) |

Programa: `respaldo.py` (menú 53/54). Se programa diario con el Programador
de tareas de Windows (`schtasks`, ver encabezado de `respaldo.py`) o `cron`.

Justificación:

- **Remoto**: el respaldo se toma por red con las mismas cadenas cifradas;
  la carpeta `BACKUP_DIR` debe estar en un disco distinto o sincronizada con
  almacenamiento en la nube (OneDrive, S3), para no perder el respaldo junto
  con el servidor.
- **Dos niveles**: el respaldo del proveedor protege la instancia completa;
  el de `respaldo.py` es portátil (se restaura en otro proveedor o en local)
  y se puede mostrar en el video.
- **Prioridad**: PostgreSQL guarda lo irrecuperable (ventas). Redis se puede
  reconstruir casi entero desde PostgreSQL con `seed.py`; lo que se perdería
  sin respaldo son sesiones, carritos y apartados vivos, todos de minutos.
- Restaurar PostgreSQL no restaura roles (`pg_dumpall --roles-only` requiere
  superusuario): se reaplica `02_usuarios_roles.sql`.

## 8. Consultas eficientes

| Consulta | Apoyo |
|---|---|
| Historial del alumno | `idx_pedidos_usuario_fecha (user_id, creado_en DESC)`: Index Scan + LIMIT sin ordenar (menú 44 muestra el `EXPLAIN ANALYZE`) |
| Menú de un negocio | `idx_productos_negocio` parcial `WHERE activo` |
| Inventario bajo | `idx_productos_stock_bajo` parcial `WHERE activo AND stock <= 10` |
| Ventas por producto / ranking | `idx_lineas_producto ... INCLUDE (cantidad)`: permite resolver la suma solo con el índice |
| Kardex | `idx_movimientos_producto (product_id, creado_en DESC)` |
| Stock en varias filas | `product_id = ANY(%s)`: una consulta, no una por línea |
| Redis: recorrer namespaces | `SCAN` en lotes, nunca `KEYS` (bloquea el servidor; además prohibido por ACL) |
| Redis: top de ventas | Sorted Set, `ZREVRANGE` O(log n + k) |
| Redis: varios comandos | Pipelines y scripts: un viaje de red |

## 9. Diccionario de datos

### PostgreSQL — esquema `lpu`

**negocios**

| Columna | Tipo | Restricciones | Descripción |
|---|---|---|---|
| business_id | VARCHAR(10) | PK | Identificador (`n001`) |
| nombre | VARCHAR(80) | NOT NULL, UNIQUE | Nombre comercial |
| tipo | VARCHAR(10) | CHECK fijo/temporal | Fijo cobra en app; temporal solo apartado |
| verificado | BOOLEAN | DEFAULT false | Validado por la universidad |
| creado_en | TIMESTAMPTZ | DEFAULT now() | Alta |

**usuarios**

| Columna | Tipo | Restricciones | Descripción |
|---|---|---|---|
| user_id | VARCHAR(10) | PK | `u001` |
| nombre | VARCHAR(80) | NOT NULL | |
| correo | VARCHAR(120) | NOT NULL, UNIQUE, CHECK `@` | |
| rol | VARCHAR(10) | CHECK usuario/negocio/admin | |
| activo | BOOLEAN | DEFAULT true | Baja lógica |
| creado_en | TIMESTAMPTZ | DEFAULT now() | |

**productos**

| Columna | Tipo | Restricciones | Descripción |
|---|---|---|---|
| product_id | VARCHAR(10) | PK | `p001`, igual que la clave de Redis |
| business_id | VARCHAR(10) | FK negocios, NOT NULL | |
| nombre | VARCHAR(80) | NOT NULL, UNIQUE por negocio | |
| precio | NUMERIC(10,2) | CHECK > 0 | Precio vigente |
| stock | INTEGER | CHECK >= 0 | Existencia física |
| activo | BOOLEAN | DEFAULT true | Baja lógica (conserva historial) |
| actualizado_en | TIMESTAMPTZ | trigger | Última modificación |

**pedidos**

| Columna | Tipo | Restricciones | Descripción |
|---|---|---|---|
| pedido_id | BIGINT IDENTITY | PK | |
| folio | VARCHAR(12) | NOT NULL, UNIQUE | Folio de Redis (`LPU00012`) |
| user_id | VARCHAR(10) | FK usuarios | Alumno |
| total | NUMERIC(12,2) | CHECK >= 0 | Suma de líneas |
| estado | VARCHAR(10) | CHECK liberado/entregado/cancelado | |
| creado_en | TIMESTAMPTZ | DEFAULT now() | Momento de la liberación |

**pedido_lineas**

| Columna | Tipo | Restricciones | Descripción |
|---|---|---|---|
| pedido_id | BIGINT | PK, FK pedidos ON DELETE CASCADE | |
| product_id | VARCHAR(10) | PK, FK productos | |
| cantidad | INTEGER | CHECK > 0 | |
| precio_unitario | NUMERIC(10,2) | CHECK > 0 | Precio pactado al apartar |

**movimientos_inventario** (kardex)

| Columna | Tipo | Restricciones | Descripción |
|---|---|---|---|
| movimiento_id | BIGINT IDENTITY | PK | |
| product_id | VARCHAR(10) | FK productos | |
| tipo | VARCHAR(10) | CHECK venta/reabasto/ajuste | |
| cantidad | INTEGER | CHECK <> 0 | Negativa = salida |
| pedido_id | BIGINT | FK pedidos; obligatorio si `tipo = venta` | |
| usuario_bd | NAME | DEFAULT current_user | Auditoría: qué usuario de BD lo hizo |
| creado_en | TIMESTAMPTZ | DEFAULT now() | |

### Redis — namespace `lpu:`

| Clave | Tipo | TTL | Campos / contenido |
|---|---|---|---|
| `lpu:session:{token}` | Hash | 1800 s | user_id, nombre, rol, login_at |
| `lpu:user:{id}:sessions` | Set | 1800 s | tokens activos |
| `lpu:cart:{user_id}` | Hash | 3600 s | product_id → cantidad |
| `lpu:product:{id}` | Hash | — | nombre, business_id, precio, stock **disponible** |
| `lpu:business:{id}` | Hash | — | nombre, tipo, verificado |
| `lpu:business:{id}:products` | Set | — | product_id del negocio |
| `lpu:businesses` | Set | — | índice de negocios |
| `lpu:hold:{folio}` | Hash | 900 s | order_id, user_id, total, estado, creado_en, items, liberando_en |
| `lpu:hold:{folio}:items` | String (JSON) | — | items del apartado para devolver stock |
| `lpu:holds` | Set | — | folios pendientes (token de reconciliación) |
| `lpu:order:{folio}` | Hash | — | pedido liberado |
| `lpu:user:{id}:orders` | List | — | últimos 10 folios |
| `lpu:ranking:products` | Sorted Set | — | product_id → unidades vendidas |
| `lpu:seq:order` | String | — | contador de folios (`INCR`) |

## 10. Manual de usuario

Ver README, secciones 3 a 5 (instalación, carga y recorrido del menú).
