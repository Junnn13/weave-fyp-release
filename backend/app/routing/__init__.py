"""Production router selection and explicit version metadata."""

from app.routing.router_v04 import ROUTER_VERSION, route_v04


DEFAULT_ROUTER = route_v04
DEFAULT_ROUTER_VERSION = ROUTER_VERSION

__all__ = ("DEFAULT_ROUTER", "DEFAULT_ROUTER_VERSION")
