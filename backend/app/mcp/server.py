from mcp.server.fastmcp import FastMCP

from app.mcp.tools.restaurants import register_restaurant_tools
from app.mcp.tools.cart import register_cart_tools
from app.mcp.tools.orders import register_order_tools


mcp = FastMCP(
    name="Twiggy Genie",
    instructions=(
        "You are connected to Twiggy Genie, a food ordering service. "
        "Use the available tools to search restaurants, view menus, "
        "manage carts, place orders and track orders."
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