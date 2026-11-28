-- =============================================================================
-- Lion Pick Up - 02_usuarios_roles.sql
-- Roles (grupos sin login), usuarios de aplicacion y privilegios minimos.
--
-- Las contrasenas NO estan en el repositorio: se pasan como variables de psql
-- leidas del entorno. Ejemplo (PowerShell):
--
--   psql "postgresql://postgres@HOST:5432/lionpickup?sslmode=require" `
--        -v admin_pw="$env:PG_ADMIN_PASSWORD" `
--        -v app_pw="$env:PG_APP_PASSWORD" `
--        -v lectura_pw="$env:PG_LECTURA_PASSWORD" `
--        -f sql/02_usuarios_roles.sql
--
-- Matriz de privilegios:
--   rol_admin   -> todo sobre el esquema lpu (catalogo, precios, reabasto).
--   rol_cliente -> lo que usa la app al vender: leer catalogo, insertar
--                  pedidos/lineas/movimientos y actualizar SOLO la columna stock.
--   rol_lectura -> SELECT de todo (reportes y respaldos con pg_dump).
-- =============================================================================

\set ON_ERROR_STOP on

-- Falla temprano si no se pasaron las contrasenas.
\if :{?admin_pw}
\else
  \echo 'Falta -v admin_pw=...'
  \quit
\endif
\if :{?app_pw}
\else
  \echo 'Falta -v app_pw=...'
  \quit
\endif
\if :{?lectura_pw}
\else
  \echo 'Falta -v lectura_pw=...'
  \quit
\endif

SET password_encryption = 'scram-sha-256';

-- Roles de grupo (NOLOGIN) y usuarios (LOGIN), idempotente.
DO $$
DECLARE r TEXT;
BEGIN
    FOREACH r IN ARRAY ARRAY['rol_admin', 'rol_cliente', 'rol_lectura'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN', r);
        END IF;
    END LOOP;
    FOREACH r IN ARRAY ARRAY['lpu_admin', 'lpu_app', 'lpu_lectura'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('CREATE ROLE %I LOGIN', r);
        END IF;
    END LOOP;
END
$$;

ALTER ROLE lpu_admin   LOGIN PASSWORD :'admin_pw'   CONNECTION LIMIT 5;
ALTER ROLE lpu_app     LOGIN PASSWORD :'app_pw'     CONNECTION LIMIT 20;
ALTER ROLE lpu_lectura LOGIN PASSWORD :'lectura_pw' CONNECTION LIMIT 5;

GRANT rol_admin   TO lpu_admin;
GRANT rol_cliente TO lpu_app;
GRANT rol_lectura TO lpu_lectura;

-- Limites que protegen al servidor ante bloqueos largos (concurrencia).
ALTER ROLE lpu_app SET lock_timeout = '5s';
ALTER ROLE lpu_app SET statement_timeout = '15s';
ALTER ROLE lpu_app SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE lpu_app SET search_path = lpu;
ALTER ROLE lpu_admin SET search_path = lpu;
ALTER ROLE lpu_lectura SET search_path = lpu;
ALTER ROLE lpu_lectura SET default_transaction_read_only = on;

-- Nadie entra por omision: solo los roles explicitos.
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO rol_admin, rol_cliente, rol_lectura',
              current_database()) \gexec
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA lpu FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA lpu FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA lpu FROM PUBLIC;

GRANT USAGE ON SCHEMA lpu TO rol_admin, rol_cliente, rol_lectura;

-- rol_admin -------------------------------------------------------------------
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA lpu TO rol_admin;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA lpu TO rol_admin;

-- rol_cliente -----------------------------------------------------------------
GRANT SELECT ON lpu.negocios, lpu.usuarios, lpu.productos,
                lpu.pedidos, lpu.pedido_lineas, lpu.movimientos_inventario,
                lpu.v_ventas_por_negocio, lpu.v_pedidos_detalle
      TO rol_cliente;
GRANT INSERT ON lpu.pedidos, lpu.pedido_lineas, lpu.movimientos_inventario TO rol_cliente;
-- Privilegio por columna: puede descontar stock (y hacer SELECT ... FOR UPDATE),
-- pero no puede cambiar precios ni nombres.
GRANT UPDATE (stock) ON lpu.productos TO rol_cliente;

-- rol_lectura -----------------------------------------------------------------
GRANT SELECT ON ALL TABLES IN SCHEMA lpu TO rol_lectura;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA lpu TO rol_lectura;

-- Tablas que se creen despues heredan los mismos permisos.
ALTER DEFAULT PRIVILEGES IN SCHEMA lpu GRANT SELECT ON TABLES TO rol_lectura;
ALTER DEFAULT PRIVILEGES IN SCHEMA lpu GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO rol_admin;

-- Verificacion rapida.
SELECT r.rolname AS usuario, string_agg(g.rolname, ', ') AS miembro_de
FROM pg_roles r
JOIN pg_auth_members m ON m.member = r.oid
JOIN pg_roles g ON g.oid = m.roleid
WHERE r.rolname LIKE 'lpu\_%'
GROUP BY r.rolname ORDER BY 1;
