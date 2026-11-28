-- =============================================================================
-- Lion Pick Up - 03_datos_prueba.sql
-- Datos de ejemplo. Se ejecuta como dueno de la base (TRUNCATE ... RESTART IDENTITY):
--   psql "postgresql://postgres@HOST:5432/lionpickup?sslmode=require" -f sql/03_datos_prueba.sql
-- Despues: python seed.py --limpiar   (carga Redis a partir de PostgreSQL)
-- =============================================================================

\set ON_ERROR_STOP on

BEGIN;

TRUNCATE lpu.movimientos_inventario, lpu.pedido_lineas, lpu.pedidos,
         lpu.productos, lpu.usuarios, lpu.negocios RESTART IDENTITY CASCADE;

INSERT INTO lpu.negocios (business_id, nombre, tipo, verificado) VALUES
    ('n001', 'Cafeteria Central', 'fijo',     TRUE),
    ('n002', 'Sushi Leon',        'fijo',     TRUE),
    ('n003', 'Brownies de Ana',   'temporal', TRUE),
    ('n004', 'Tortas El Puma',    'temporal', FALSE);

INSERT INTO lpu.usuarios (user_id, nombre, correo, rol) VALUES
    ('u001', 'Aslan',     'aslan.demo@anahuac.test',    'usuario'),
    ('u002', 'Mariana',   'mariana.demo@anahuac.test',  'usuario'),
    ('u003', 'Diego',     'diego.demo@anahuac.test',    'usuario'),
    ('u004', 'Ana',       'ana.demo@anahuac.test',      'negocio'),
    ('u900', 'Admin LPU', 'admin.demo@anahuac.test',    'admin');

INSERT INTO lpu.productos (product_id, business_id, nombre, precio, stock) VALUES
    ('p001', 'n001', 'Sandwich de jamon',  48.00, 25),
    ('p002', 'n001', 'Cafe americano',     28.00, 60),
    ('p003', 'n001', 'Ensalada Cesar',     65.00, 12),
    ('p004', 'n002', 'Roll California',    95.00, 18),
    ('p005', 'n002', 'Gyozas (6 pz)',      72.00, 20),
    ('p006', 'n003', 'Brownie de nuez',    35.00,  8),
    ('p007', 'n003', 'Galleta red velvet', 30.00,  4),
    ('p008', 'n004', 'Torta de milanesa',  55.00, 15),
    ('p009', 'n004', 'Agua de horchata',   22.00, 30);

-- Inventario inicial en el kardex.
INSERT INTO lpu.movimientos_inventario (product_id, tipo, cantidad)
SELECT product_id, 'reabasto', stock FROM lpu.productos;

-- Historial de pedidos ya liberados (alimenta el ranking al sincronizar Redis).
INSERT INTO lpu.pedidos (folio, user_id, total, creado_en) VALUES
    ('LPU00001', 'u001', 0, now() - interval '5 days'),
    ('LPU00002', 'u002', 0, now() - interval '4 days'),
    ('LPU00003', 'u003', 0, now() - interval '3 days'),
    ('LPU00004', 'u001', 0, now() - interval '2 days'),
    ('LPU00005', 'u002', 0, now() - interval '1 day');

INSERT INTO lpu.pedido_lineas (pedido_id, product_id, cantidad, precio_unitario)
SELECT p.pedido_id, v.product_id, v.cantidad, pr.precio
FROM (VALUES
        ('LPU00001', 'p002', 12), ('LPU00001', 'p001', 6),
        ('LPU00002', 'p002', 10), ('LPU00002', 'p006', 5),
        ('LPU00003', 'p004',  9), ('LPU00003', 'p001', 8),
        ('LPU00004', 'p002', 18), ('LPU00004', 'p006', 10), ('LPU00004', 'p008', 6),
        ('LPU00005', 'p001',  8)
     ) AS v (folio, product_id, cantidad)
JOIN lpu.pedidos   p  ON p.folio = v.folio
JOIN lpu.productos pr ON pr.product_id = v.product_id;

UPDATE lpu.pedidos p
SET total = s.total
FROM (SELECT pedido_id, SUM(cantidad * precio_unitario) AS total
      FROM lpu.pedido_lineas GROUP BY pedido_id) s
WHERE s.pedido_id = p.pedido_id;

INSERT INTO lpu.movimientos_inventario (product_id, tipo, cantidad, pedido_id, creado_en)
SELECT l.product_id, 'venta', -l.cantidad, l.pedido_id, p.creado_en
FROM lpu.pedido_lineas l JOIN lpu.pedidos p USING (pedido_id);

COMMIT;

ANALYZE lpu.negocios, lpu.usuarios, lpu.productos, lpu.pedidos,
        lpu.pedido_lineas, lpu.movimientos_inventario;

SELECT 'negocios' AS tabla, COUNT(*) FROM lpu.negocios
UNION ALL SELECT 'usuarios', COUNT(*) FROM lpu.usuarios
UNION ALL SELECT 'productos', COUNT(*) FROM lpu.productos
UNION ALL SELECT 'pedidos', COUNT(*) FROM lpu.pedidos
UNION ALL SELECT 'pedido_lineas', COUNT(*) FROM lpu.pedido_lineas;
