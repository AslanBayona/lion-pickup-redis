"""Interfaz de linea de comandos (menu) para la demostracion en vivo."""

from . import analytics, cart, catalog, config, db, keys, orders, sessions

LINEA = "-" * 62


def _titulo(texto: str) -> None:
    print(f"\n{LINEA}\n{texto}\n{LINEA}")


def _pedir(mensaje: str, defecto: str = "") -> str:
    valor = input(f"{mensaje}{f' [{defecto}]' if defecto else ''}: ").strip()
    return valor or defecto


def _pedir_entero(mensaje: str, defecto: int) -> int:
    try:
        return int(_pedir(mensaje, str(defecto)))
    except ValueError:
        print("Valor no numerico, se usa el valor por omision.")
        return defecto


class App:
    """Estado de la sesion de consola."""

    def __init__(self) -> None:
        self.token: str | None = None
        self.user_id: str | None = None

    # --- Sesiones -----------------------------------------------------------

    def iniciar_sesion(self) -> None:
        _titulo("Iniciar sesion (CREATE sobre Redis)")
        user_id = _pedir("ID de usuario", "u001")
        nombre = _pedir("Nombre", "Aslan")
        rol = _pedir("Rol (usuario/negocio)", "usuario")
        self.token = sessions.login(user_id, nombre, rol)
        self.user_id = user_id
        print(f"\nSesion creada. Token: {self.token}")
        print(f"Clave en Redis: {keys.session(self.token)}")
        print(f"Expira en {config.SESSION_TTL} s (TTL automatico).")

    def ver_sesion(self) -> None:
        _titulo("Consultar sesion (READ + TTL)")
        token = _pedir("Token", self.token or "")
        datos = sessions.get_session(token)
        if datos is None:
            print("No existe la sesion: o nunca existio o ya expiro por TTL.")
            return
        for campo, valor in datos.items():
            print(f"  {campo}: {valor}")

    def renovar_sesion(self) -> None:
        _titulo("Renovar sesion (UPDATE del TTL)")
        token = _pedir("Token", self.token or "")
        if sessions.renew(token):
            print(f"TTL reiniciado a {config.SESSION_TTL} s.")
        else:
            print("No existe la sesion.")

    def cerrar_sesion(self) -> None:
        _titulo("Cerrar sesion (DELETE)")
        token = _pedir("Token", self.token or "")
        if sessions.logout(token):
            print("Sesion eliminada de Redis.")
            if token == self.token:
                self.token = None
                self.user_id = None
        else:
            print("No existe la sesion.")

    def listar_sesiones(self) -> None:
        _titulo("Sesiones activas (SCAN por namespace)")
        activas = sessions.active_sessions()
        if not activas:
            print("Sin sesiones activas.")
            return
        for sesion in activas:
            print(
                f"  {sesion['token'][:12]}... | {sesion['nombre']:<10} "
                f"| {sesion['rol']:<8} | TTL {sesion['ttl_restante']} s"
            )

    # --- Catalogo -----------------------------------------------------------

    def listar_negocios(self) -> None:
        _titulo("Negocios (SMEMBERS + HGETALL)")
        for negocio in catalog.list_businesses():
            verificado = "si" if negocio["verificado"] == "1" else "no"
            print(
                f"  {negocio['business_id']:<8} | {negocio['nombre']:<24} "
                f"| {negocio['tipo']:<8} | verificado: {verificado}"
            )

    def listar_productos(self) -> None:
        _titulo("Productos (SCAN por namespace)")
        for producto in catalog.list_all_products():
            print(
                f"  {producto['product_id']:<8} | {producto['nombre']:<26} "
                f"| ${float(producto['precio']):>6.2f} | stock {producto['stock']:>3} "
                f"| {producto['business_id']}"
            )

    def alta_producto(self) -> None:
        _titulo("Alta/actualizacion de producto (CREATE/UPDATE)")
        product_id = _pedir("ID del producto", "p999")
        business_id = _pedir("ID del negocio", "n001")
        nombre = _pedir("Nombre", "Producto nuevo")
        precio = float(_pedir("Precio", "35"))
        stock = _pedir_entero("Stock", 10)
        catalog.upsert_product(product_id, business_id, nombre, precio, stock)
        print(f"Guardado en {keys.product(product_id)}")

    def cambiar_precio(self) -> None:
        _titulo("Cambiar precio (UPDATE de un campo del Hash)")
        product_id = _pedir("ID del producto", "p001")
        precio = float(_pedir("Nuevo precio", "40"))
        print("Actualizado." if catalog.update_price(product_id, precio) else "No existe.")

    def ajustar_stock(self) -> None:
        _titulo("Ajustar inventario (HINCRBY atomico)")
        product_id = _pedir("ID del producto", "p001")
        delta = _pedir_entero("Cantidad (+/-)", 5)
        nuevo = catalog.adjust_stock(product_id, delta)
        print(f"Nuevo stock: {nuevo}" if nuevo is not None else "No existe.")

    def borrar_producto(self) -> None:
        _titulo("Eliminar producto (DELETE)")
        product_id = _pedir("ID del producto", "p999")
        print("Eliminado." if catalog.delete_product(product_id) else "No existe.")

    # --- Carrito ------------------------------------------------------------

    def _requiere_sesion(self) -> bool:
        if self.user_id is None:
            print("\nPrimero inicia sesion (opcion 1).")
            return False
        return True

    def agregar_carrito(self) -> None:
        if not self._requiere_sesion():
            return
        _titulo("Agregar al carrito (HINCRBY + EXPIRE)")
        product_id = _pedir("ID del producto", "p001")
        cantidad = _pedir_entero("Cantidad", 1)
        resultado = cart.add_item(self.user_id, product_id, cantidad)
        if resultado is None:
            print("Ese producto no existe.")
            return
        print(f"Cantidad en el carrito: {resultado}")
        print(f"El carrito expira en {config.CART_TTL} s si no hay actividad.")

    def ver_carrito(self) -> None:
        if not self._requiere_sesion():
            return
        _titulo("Carrito (READ + TTL)")
        carrito = cart.get_cart(self.user_id)
        if not carrito["lineas"]:
            print("Carrito vacio.")
            return
        for linea in carrito["lineas"]:
            print(
                f"  {linea['product_id']:<6} | {linea['nombre']:<26} "
                f"| {linea['cantidad']:>2} x ${linea['precio']:>6.2f} "
                f"= ${linea['importe']:>7.2f}"
            )
        print(f"\n  TOTAL: ${carrito['total']:.2f}")
        print(f"  TTL restante: {carrito['ttl_restante']} s")

    def quitar_carrito(self) -> None:
        if not self._requiere_sesion():
            return
        _titulo("Quitar linea del carrito (HDEL)")
        product_id = _pedir("ID del producto", "p001")
        print("Quitado." if cart.remove_item(self.user_id, product_id) else "No estaba.")

    def vaciar_carrito(self) -> None:
        if not self._requiere_sesion():
            return
        _titulo("Vaciar carrito (DEL)")
        print("Vaciado." if cart.clear_cart(self.user_id) else "Ya estaba vacio.")

    # --- Apartados y pedidos ------------------------------------------------

    def crear_apartado(self) -> None:
        if not self._requiere_sesion():
            return
        _titulo("Crear apartado (reserva de stock con TTL)")
        resultado = orders.create_hold(self.user_id)
        if resultado is None:
            print("El carrito esta vacio.")
            return
        if "error" in resultado:
            print(resultado["error"])
            return
        print(f"Folio: {resultado['order_id']}")
        print(f"Total: ${resultado['total']:.2f}")
        print(f"El apartado expira en {resultado['expira_en']} s.")

    def ver_apartado(self) -> None:
        _titulo("Consultar apartado (HGETALL + TTL)")
        order_id = _pedir("Folio", "LPU00001")
        datos = orders.get_hold(order_id)
        if datos is None:
            print("No existe: ya se libero, se cancelo o expiro por TTL.")
            return
        print(f"  usuario: {datos['user_id']}")
        print(f"  total:   ${float(datos['total']):.2f}")
        print(f"  estado:  {datos['estado']}")
        print(f"  TTL:     {datos['ttl_restante']} s")
        for item in datos["items"]:
            print(f"    - {item['product_id']} x {item['cantidad']}")

    def liberar_apartado(self) -> None:
        _titulo("Liberar pedido (ZINCRBY ranking + LPUSH historial)")
        order_id = _pedir("Folio", "LPU00001")
        resultado = orders.release_hold(order_id)
        if resultado is None:
            print("No existe el apartado.")
            return
        print(f"Pedido {resultado['order_id']} liberado por ${resultado['total']:.2f}")

    def cancelar_apartado(self) -> None:
        _titulo("Cancelar apartado (devuelve inventario)")
        order_id = _pedir("Folio", "LPU00001")
        print("Cancelado." if orders.cancel_hold(order_id) else "No existe.")

    def reconciliar(self) -> None:
        _titulo("Reconciliar apartados vencidos (SMEMBERS + EXISTS)")
        vencidos = orders.reconcile_expired_holds()
        if not vencidos:
            print("Sin apartados vencidos.")
            return
        print(f"Apartados vencidos depurados: {', '.join(vencidos)}")

    def historial(self) -> None:
        if not self._requiere_sesion():
            return
        _titulo("Historial de pedidos (LRANGE)")
        historial = orders.order_history(self.user_id)
        if not historial:
            print("Sin pedidos liberados.")
            return
        for pedido in historial:
            print(
                f"  {pedido['order_id']} | ${float(pedido['total']):>8.2f} "
                f"| {pedido['estado']}"
            )

    # --- Analitica ----------------------------------------------------------

    def ranking(self) -> None:
        _titulo("Top de productos (ZREVRANGE WITHSCORES)")
        top = analytics.top_products()
        if not top:
            print("Aun no hay ventas liberadas.")
            return
        for posicion, producto in enumerate(top, start=1):
            print(f"  {posicion}. {producto['nombre']:<26} {producto['unidades']} u.")

    def inventario_bajo(self) -> None:
        _titulo("Inventario bajo")
        umbral = _pedir_entero("Umbral", 5)
        bajos = analytics.low_stock(umbral)
        if not bajos:
            print("Sin productos por debajo del umbral.")
            return
        for producto in bajos:
            print(f"  {producto['product_id']:<6} {producto['nombre']:<26} stock {producto['stock']}")

    def expiraciones(self) -> None:
        _titulo("Claves con expiracion activa (SCAN + TTL)")
        registros = analytics.expirations()
        if not registros:
            print("Sin claves con TTL.")
            return
        for registro in registros:
            print(f"  {registro['tipo']:<9} | TTL {registro['ttl']:>5} s | {registro['clave']}")

    def estado_servidor(self) -> None:
        _titulo("Estado de la instancia en la nube (INFO)")
        for campo, valor in db.server_info().items():
            print(f"  {campo}: {valor}")


MENU = """
==============================================================
  LION PICK UP - Capa de sesiones y apartados (Redis Cloud)
==============================================================
  SESIONES                      CARRITO
   1. Iniciar sesion             10. Agregar producto
   2. Consultar sesion           11. Ver carrito
   3. Renovar sesion             12. Quitar producto
   4. Cerrar sesion              13. Vaciar carrito
   5. Sesiones activas
                                 APARTADOS Y PEDIDOS
  CATALOGO                       20. Crear apartado
   6. Negocios                   21. Consultar apartado
   7. Productos                  22. Liberar pedido
   8. Alta de producto           23. Cancelar apartado
   9. Cambiar precio             24. Reconciliar vencidos
  14. Ajustar inventario         25. Historial de pedidos
  15. Eliminar producto
                                 ANALITICA
                                 30. Top de productos
                                 31. Inventario bajo
                                 32. Claves con TTL
                                 33. Estado del servidor
   0. Salir
"""


def main() -> None:
    """Punto de entrada del menu."""
    print("Conectando a la instancia de Redis en la nube...")
    try:
        db.ping()
    except Exception as error:  # noqa: BLE001
        print(f"\nNo se pudo conectar: {error}")
        print("Revisa las credenciales del archivo .env")
        return
    print("Conexion establecida.")

    app = App()
    acciones = {
        "1": app.iniciar_sesion,
        "2": app.ver_sesion,
        "3": app.renovar_sesion,
        "4": app.cerrar_sesion,
        "5": app.listar_sesiones,
        "6": app.listar_negocios,
        "7": app.listar_productos,
        "8": app.alta_producto,
        "9": app.cambiar_precio,
        "10": app.agregar_carrito,
        "11": app.ver_carrito,
        "12": app.quitar_carrito,
        "13": app.vaciar_carrito,
        "14": app.ajustar_stock,
        "15": app.borrar_producto,
        "20": app.crear_apartado,
        "21": app.ver_apartado,
        "22": app.liberar_apartado,
        "23": app.cancelar_apartado,
        "24": app.reconciliar,
        "25": app.historial,
        "30": app.ranking,
        "31": app.inventario_bajo,
        "32": app.expiraciones,
        "33": app.estado_servidor,
    }

    while True:
        print(MENU)
        if app.user_id:
            print(f"  Sesion activa: {app.user_id}")
        opcion = input("  Opcion: ").strip()
        if opcion == "0":
            print("Hasta luego.")
            return
        accion = acciones.get(opcion)
        if accion is None:
            print("Opcion no valida.")
            continue
        try:
            accion()
        except Exception as error:  # noqa: BLE001
            print(f"Error: {error}")
