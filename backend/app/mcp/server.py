import os

from urllib.parse import urlparse

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from app.mcp.tools.restaurants import register_restaurant_tools
from app.mcp.tools.cart import register_cart_tools
from app.mcp.tools.orders import register_order_tools


allowed_hosts = [
    "localhost",
    "localhost:*",
    "127.0.0.1",
    "127.0.0.1:*"
]

for value in (
    os.getenv("MCP_SERVER_URL", ""),
    os.getenv("RAILWAY_PUBLIC_DOMAIN", "")
):
    value = value.strip()
    if not value:
        continue
    netloc = urlparse(value).netloc if "://" in value else value
    if netloc and netloc not in allowed_hosts:
        allowed_hosts.append(netloc)

for host in os.getenv("MCP_ALLOWED_HOSTS", "").split(","):
    host = host.strip()
    if host and host not in allowed_hosts:
        allowed_hosts.append(host)


mcp = FastMCP(
    name="Twiggy Genie",
    instructions=(
        "You are connected to Twiggy Genie, a food ordering service. "
        "Use the available tools to search restaurants, view menus, "
        "manage carts, place orders and track orders."
    ),
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=[]
    )
)


@mcp.tool()
def health_check() -> str:
    """Check whether the Twiggy Genie MCP server is running."""
    return "Twiggy Genie MCP server is running."


# Register each group exactly once.
register_restaurant_tools(mcp)
register_cart_tools(mcp)
register_order_tools(mcp)