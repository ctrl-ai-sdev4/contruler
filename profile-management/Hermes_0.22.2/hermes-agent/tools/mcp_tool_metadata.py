"""Completeness checks for the Metadata consumer of paginated MCP lists."""
import inspect


def checked_list_method(method):
    cursors = set()
    observation = {"complete": False}

    async def checked(cursor=None):
        if cursor is None:
            result = await method()
        else:
            try:
                signature = inspect.signature(method)
            except (TypeError, ValueError):
                accepts_params = True
            else:
                accepts_params = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD or
                    (p.name == "params" and p.kind != inspect.Parameter.POSITIONAL_ONLY)
                    for p in signature.parameters.values())
            if accepts_params:
                from mcp import types
                request_type = getattr(types, "PaginatedRequestParams", None)
                result = await method(params=request_type(cursor=cursor)) if request_type else await method(cursor=cursor)
            else:
                result = await method(cursor=cursor)
        next_cursor = getattr(result, "nextCursor", getattr(result, "next_cursor", None))
        if next_cursor is not None and (not isinstance(next_cursor, str) or not next_cursor):
            raise ValueError("Invalid MCP pagination cursor")
        if next_cursor in cursors:
            raise ValueError("Repeated MCP pagination cursor")
        if next_cursor is not None:
            cursors.add(next_cursor)
        observation["complete"] = next_cursor is None
        return result

    return checked, observation


async def complete_tools(server, list_method, cache_meta_out=None):
    from tools.mcp_tool_common import _core
    checked, observation = checked_list_method(list_method)
    tools = await _core._paginate_full_list(checked, "tools", server.name, cache_meta_out=cache_meta_out)
    if not observation["complete"]:
        raise ValueError("MCP tool pagination truncated; refusing partial snapshot")
    names = [tool.name for tool in tools]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate MCP tool names")
    return tools
