-- =============================================================================
-- Lion Pick Up - Base de datos relacional (PostgreSQL 14+)
-- 01_esquema.sql: esquema, tablas, restricciones, indices y vistas.
--
-- PostgreSQL guarda lo PERMANENTE: negocios, usuarios, productos con su
-- existencia fisica, pedidos confirmados, sus lineas y el kardex de inventario.
-- Redis conserva lo de alta rotacion (sesiones, carritos, apartados, ranking).
--
-- Ejecucion (como superusuario o dueno de la base):
--   psql "postgresql://postgres@HOST:5432/postgres" -c "CREATE DATABASE lionpickup"
--   psql "postgresql://postgres@HOST:5432/lionpickup" -f sql/01_esquema.sql
-- =============================================================================

\set ON_ERROR_STOP on

BEGIN;

DROP SCHEMA IF EXISTS lpu CASCADE;
CREATE SCHEMA lpu;

-- -----------------------------------------------------------------------------
-- Catalogos
-- -----------------------------------------------------------------------------
CREATE TABLE lpu.negocios (
    business_id   VARCHAR(10)  PRIMARY KEY,
    nombre        VARCHAR(80)  NOT NULL,
    tipo          VARCHAR(10)  NOT NULL CHECK (tipo IN ('fijo', 'temporal')),
    verificado    BOOLEAN      NOT NULL DEFAULT FALSE,
    creado_en     TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT negocios_nombre_unico UNIQUE (nombre)
);

CREATE TABLE lpu.usuarios (
    user_id       VARCHAR(10)  PRIMARY KEY,
    nombre        VARCHAR(80)  NOT NULL,
    correo        VARCHAR(120) NOT NULL UNIQUE CHECK (correo LIKE '%_@_%'),
    rol           VARCHAR(10)  NOT NULL DEFAULT 'usuario'
                               CHECK (rol IN ('usuario', 'negocio', 'admin')),
    activo        BOOLEAN      NOT NULL DEFAULT TRUE,
    creado_en     TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE TABLE lpu.productos (
    product_id     VARCHAR(10)   PRIMARY KEY,
    business_id    VARCHAR(10)   NOT NULL REFERENCES lpu.negocios (business_id)
                                 ON UPDATE CASCADE ON DELETE RESTRICT,
    nombre         VARCHAR(80)   NOT NULL,
    precio         NUMERIC(10,2) NOT NULL CHECK (precio > 0),
    -- Existencia fisica. Nunca negativa: es la ultima linea de defensa
    -- contra la sobreventa aunque falle la logica de la aplicacion.
    stock          INTEGER       NOT NULL CHECK (stock >= 0),
    activo         BOOLEAN       NOT NULL DEFAULT TRUE,
    actualizado_en TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT productos_nombre_por_negocio UNIQUE (business_id, nombre)
);

-- -----------------------------------------------------------------------------
-- Pedidos (se escriben al LIBERAR el apartado de Redis)
-- -----------------------------------------------------------------------------
CREATE TABLE lpu.pedidos (
    pedido_id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Folio emitido por Redis (INCR lpu:seq:order). UNIQUE hace idempotente la
    -- escritura: reintentar la liberacion del mismo apartado no duplica el pedido.
    folio         VARCHAR(12)   NOT NULL UNIQUE,
    user_id       VARCHAR(10)   NOT NULL REFERENCES lpu.usuarios (user_id),
    total         NUMERIC(12,2) NOT NULL CHECK (total >= 0),
    estado        VARCHAR(10)   NOT NULL DEFAULT 'liberado'
                                CHECK (estado IN ('liberado', 'entregado', 'cancelado')),
    creado_en     TIMESTAMPTZ   NOT NULL DEFAULT now()
);

CREATE TABLE lpu.pedido_lineas (
    pedido_id        BIGINT        NOT NULL REFERENCES lpu.pedidos (pedido_id) ON DELETE CASCADE,
    product_id       VARCHAR(10)   NOT NULL REFERENCES lpu.productos (product_id),
    cantidad         INTEGER       NOT NULL CHECK (cantidad > 0),
    precio_unitario  NUMERIC(10,2) NOT NULL CHECK (precio_unitario > 0),
    PRIMARY KEY (pedido_id, product_id)
);

-- Kardex: cada cambio de existencia queda registrado (auditoria).
CREATE TABLE lpu.movimientos_inventario (
    movimiento_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id    VARCHAR(10)  NOT NULL REFERENCES lpu.productos (product_id),
    tipo          VARCHAR(10)  NOT NULL CHECK (tipo IN ('venta', 'reabasto', 'ajuste')),
    cantidad      INTEGER      NOT NULL CHECK (cantidad <> 0),
    pedido_id     BIGINT       REFERENCES lpu.pedidos (pedido_id),
    usuario_bd    NAME         NOT NULL DEFAULT current_user,
    creado_en     TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT venta_con_pedido CHECK (tipo <> 'venta' OR pedido_id IS NOT NULL)
);

-- -----------------------------------------------------------------------------
-- Indices para las consultas frecuentes
-- (las PK y UNIQUE ya crean indice: product_id, folio, correo)
-- -----------------------------------------------------------------------------
-- Productos de un negocio (menu del negocio).
CREATE INDEX idx_productos_negocio      ON lpu.productos (business_id) WHERE activo;
-- Reporte de inventario bajo: indice parcial, solo filas candidatas.
CREATE INDEX idx_productos_stock_bajo   ON lpu.productos (stock) WHERE activo AND stock <= 10;
-- Historial de pedidos de un usuario, del mas reciente al mas antiguo.
CREATE INDEX idx_pedidos_usuario_fecha  ON lpu.pedidos (user_id, creado_en DESC);
-- Ventas por producto (ranking, reconciliacion con Redis).
CREATE INDEX idx_lineas_producto        ON lpu.pedido_lineas (product_id) INCLUDE (cantidad);
-- Kardex de un producto.
CREATE INDEX idx_movimientos_producto   ON lpu.movimientos_inventario (product_id, creado_en DESC);

-- Mantiene actualizado_en sin depender de la aplicacion.
CREATE FUNCTION lpu.tocar_actualizado_en() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.actualizado_en := now();
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_productos_actualizado
    BEFORE UPDATE ON lpu.productos
    FOR EACH ROW EXECUTE FUNCTION lpu.tocar_actualizado_en();

-- -----------------------------------------------------------------------------
-- Vistas
-- -----------------------------------------------------------------------------
CREATE VIEW lpu.v_ventas_por_negocio AS
SELECT n.business_id,
       n.nombre                                   AS negocio,
       COUNT(DISTINCT p.pedido_id)                AS pedidos,
       COALESCE(SUM(l.cantidad), 0)               AS unidades,
       COALESCE(SUM(l.cantidad * l.precio_unitario), 0)::NUMERIC(12,2) AS ingresos
FROM lpu.negocios n
LEFT JOIN lpu.productos pr     ON pr.business_id = n.business_id
LEFT JOIN lpu.pedido_lineas l  ON l.product_id   = pr.product_id
LEFT JOIN lpu.pedidos p        ON p.pedido_id    = l.pedido_id AND p.estado <> 'cancelado'
GROUP BY n.business_id, n.nombre;

CREATE VIEW lpu.v_pedidos_detalle AS
SELECT p.folio, p.user_id, u.nombre AS cliente, p.estado, p.creado_en,
       l.product_id, pr.nombre AS producto, l.cantidad, l.precio_unitario,
       (l.cantidad * l.precio_unitario)::NUMERIC(12,2) AS importe
FROM lpu.pedidos p
JOIN lpu.usuarios u       ON u.user_id = p.user_id
JOIN lpu.pedido_lineas l  ON l.pedido_id = p.pedido_id
JOIN lpu.productos pr     ON pr.product_id = l.product_id;

COMMIT;
