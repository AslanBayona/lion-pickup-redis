"""Convencion de nombres de claves (key namespaces).

Todas las claves siguen el patron:

    lpu:<entidad>:<id>[:<subcoleccion>]

El prefijo 'lpu' (Lion Pick Up) aisla la aplicacion dentro de la base de
datos y permite recorrer por namespace con SCAN MATCH.
"""

PREFIX = "lpu"


def session(token: str) -> str:
    """Hash con los datos de la sesion. Expira con SESSION_TTL."""
    return f"{PREFIX}:session:{token}"


def session_pattern() -> str:
    """Patron para recorrer sesiones activas con SCAN."""
    return f"{PREFIX}:session:*"


def user_sessions(user_id: str) -> str:
    """Set con los tokens activos de un usuario."""
    return f"{PREFIX}:user:{user_id}:sessions"


def cart(user_id: str) -> str:
    """Hash producto_id -> cantidad. Expira con CART_TTL."""
    return f"{PREFIX}:cart:{user_id}"


def product(product_id: str) -> str:
    """Hash con los datos del producto. Sin expiracion."""
    return f"{PREFIX}:product:{product_id}"


def product_pattern() -> str:
    return f"{PREFIX}:product:*"


def business(business_id: str) -> str:
    """Hash con los datos del negocio. Sin expiracion."""
    return f"{PREFIX}:business:{business_id}"


def business_products(business_id: str) -> str:
    """Set con los product_id que pertenecen a un negocio."""
    return f"{PREFIX}:business:{business_id}:products"


def businesses_index() -> str:
    """Set con todos los business_id registrados."""
    return f"{PREFIX}:businesses"


def hold(order_id: str) -> str:
    """Hash del apartado pendiente. Expira con HOLD_TTL."""
    return f"{PREFIX}:hold:{order_id}"


def hold_items(order_id: str) -> str:
    """Copia SIN TTL de los items del apartado.

    El hash lpu:hold:{id} desaparece al vencer; esta copia permite devolver
    el inventario al reconciliar. Se borra cuando el apartado se resuelve.
    """
    return f"{PREFIX}:hold:{order_id}:items"


def holds_index() -> str:
    """Set con los apartados emitidos, usado para reconciliar vencidos."""
    return f"{PREFIX}:holds"


def order(order_id: str) -> str:
    """Hash del pedido liberado (confirmado). Sin expiracion."""
    return f"{PREFIX}:order:{order_id}"


def user_orders(user_id: str) -> str:
    """Lista con el historial reciente de pedidos del usuario."""
    return f"{PREFIX}:user:{user_id}:orders"


def ranking_products() -> str:
    """Sorted Set producto_id -> unidades vendidas."""
    return f"{PREFIX}:ranking:products"


def order_sequence() -> str:
    """Contador atomico para generar folios de pedido."""
    return f"{PREFIX}:seq:order"
