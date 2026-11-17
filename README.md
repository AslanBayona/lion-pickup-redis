# Lion Pick Up — Capa de sesiones, carritos y apartados en Redis Cloud

Aplicación de consola en Python conectada a una base de datos **NoSQL
clave-valor (Redis) alojada en la nube**. Gestiona el tramo de alta
rotación de una plataforma de pedidos *pick up* universitaria: sesiones de
usuario, carritos, apartados de inventario con expiración automática y
ranking de productos más vendidos.

**Autor:** Aslan Francisco Hernández Bayona — matrícula 549586
**Materia:** Bases de Datos NoSQL — Universidad Anáhuac Mayab
**Modelo NoSQL:** Clave-Valor (Redis)
**Servicio en la nube:** Redis Cloud (plan gratuito, Managed Service)

---

## 1. Requerimientos

| Requisito | Versión |
|---|---|
| Python | 3.10 o superior |
| pip | incluido con Python |
| Cuenta en Redis Cloud | plan gratuito (30 MB) |

Librerías (se instalan con `requirements.txt`):

- `redis` — driver oficial de Redis para Python (redis-py)
- `python-dotenv` — carga de credenciales desde `.env`
- `fakeredis` — solo para las pruebas automáticas (opcional)

---

## 2. Crear la base de datos en la nube

1. Entra a <https://redis.io/cloud/> y crea una cuenta gratuita.
2. Crea una base de datos nueva (**New database**) con el plan **Free 30MB**.
3. Elige proveedor y región (por ejemplo AWS / us-east-1).
4. Al terminar, copia del panel **Connect → Redis client**:
   - *Public endpoint* (host y puerto)
   - *Username* (normalmente `default`)
   - *Password*

No se usa `localhost` en ningún momento: la aplicación siempre se conecta
al endpoint público del servicio administrado.

---

## 3. Instalación

```bash
# 1. Clonar el repositorio
git clone <URL-DEL-REPOSITORIO>
cd lion-pickup-redis

# 2. Crear y activar un entorno virtual
python -m venv venv
# Windows
venv\Scripts\activate
# Linux / macOS
source venv/bin/activate

# 3. Instalar dependencias
pip install -r requirements.txt

# 4. Configurar credenciales
copy .env.example .env      # Windows
# cp .env.example .env      # Linux / macOS
```

Edita `.env` y pega la cadena de conexión de Redis Cloud:

```
REDIS_URL=redis://default:TU_PASSWORD@redis-12345.c123.us-east-1-1.ec2.redns.redis-cloud.com:12345
SESSION_TTL=1800
CART_TTL=3600
HOLD_TTL=900
```

> `.env` está en `.gitignore`: las credenciales nunca se suben al
> repositorio. El código lee todo mediante variables de entorno.

---

## 4. Ejecución

```bash
# 1. Poblar la base de datos (seeding)
python seed.py

#    Para borrar todo el namespace lpu:* y recargar desde cero:
python seed.py --limpiar

# 2. Iniciar la aplicación
python main.py
```

El menú se divide en cuatro bloques: **Sesiones**, **Catálogo**,
**Apartados y pedidos** y **Analítica**.

### Recorrido sugerido para la demostración en vivo

| Paso | Opción | Qué demuestra |
|---|---|---|
| 1 | `33` Estado del servidor | La conexión es remota (versión, memoria, clientes) |
| 2 | `1` Iniciar sesión | CREATE con `HSET` + `EXPIRE` (TTL de 30 min) |
| 3 | `2` Consultar sesión | READ con `HGETALL` + `TTL` contando hacia atrás |
| 4 | `7` Productos | SCAN sobre el namespace `lpu:product:*` |
| 5 | `10` / `11` Carrito | `HINCRBY` y renovación de TTL por actividad |
| 6 | `14` Ajustar inventario | `HINCRBY` atómico |
| 7 | `20` Crear apartado | Reserva de stock con expiración de 15 min |
| 8 | `32` Claves con TTL | Todas las claves efímeras y su cuenta regresiva |
| 9 | `22` Liberar pedido | `ZINCRBY` al ranking + `LPUSH`/`LTRIM` al historial |
| 10 | `30` Top de productos | `ZREVRANGE WITHSCORES` |
| 11 | `24` Reconciliar vencidos | Qué pasa con un apartado que expiró |

---

## 5. Estructura del repositorio

```
lion-pickup-redis/
├── main.py              # Punto de entrada
├── seed.py              # Script de carga inicial (seeding)
├── requirements.txt
├── .env.example         # Plantilla de credenciales
├── .gitignore
├── README.md
├── app/
│   ├── config.py        # Variables de entorno y políticas de TTL
│   ├── keys.py          # Convención de nombres de claves (namespaces)
│   ├── db.py            # Conexión única al servicio en la nube
│   ├── sessions.py      # Sesiones con expiración
│   ├── catalog.py       # Negocios y productos
│   ├── cart.py          # Carrito de compra
│   ├── orders.py        # Apartados y pedidos liberados
│   ├── analytics.py     # Ranking, inventario bajo, claves con TTL
│   └── cli.py           # Menú de consola
└── tests/
    └── smoke_test.py    # 36 verificaciones automáticas
```

---

## 6. Modelo de claves

| Clave | Estructura | TTL | Contenido |
|---|---|---|---|
| `lpu:session:{token}` | Hash | 1800 s | `user_id`, `nombre`, `rol`, `login_at` |
| `lpu:user:{id}:sessions` | Set | 1800 s | Tokens activos del usuario |
| `lpu:cart:{user_id}` | Hash | 3600 s | `product_id` → cantidad |
| `lpu:product:{id}` | Hash | — | `nombre`, `business_id`, `precio`, `stock` |
| `lpu:business:{id}` | Hash | — | `nombre`, `tipo`, `verificado` |
| `lpu:business:{id}:products` | Set | — | `product_id` del negocio |
| `lpu:businesses` | Set | — | Índice de negocios |
| `lpu:hold:{order_id}` | Hash | 900 s | Apartado pendiente con sus items |
| `lpu:holds` | Set | — | Folios emitidos (para reconciliar vencidos) |
| `lpu:order:{order_id}` | Hash | — | Pedido liberado |
| `lpu:user:{id}:orders` | List | — | Últimos 10 pedidos (`LTRIM`) |
| `lpu:ranking:products` | Sorted Set | — | `product_id` → unidades vendidas |
| `lpu:seq:order` | String | — | Contador atómico de folios (`INCR`) |

---

## 7. Pruebas automáticas

```bash
pip install fakeredis
python tests/smoke_test.py
```

Recorre las cuatro operaciones CRUD, la expiración por TTL, la reserva y
devolución de inventario, la reconciliación de apartados vencidos y las
consultas de ranking. No consume la instancia de la nube: usa una base en
memoria.

---

## 8. Manejo de credenciales

- Todas las credenciales viven en `.env`, fuera del control de versiones.
- `app/config.py` es el único módulo que lee variables de entorno.
- `.env.example` documenta las variables sin exponer valores reales.
