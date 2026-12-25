import argparse
import asyncio
import ipaddress
import json
import sys
from urllib.parse import urlsplit

import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client


EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "acknowledge_high_value_order",
    "place_order",
    "track_order",
    "cancel_order",
}


class SmokeFailure(Exception):
    pass


def check(label: str, condition: bool) -> None:
    if not condition:
        print(f"FAIL - {label}", file=sys.stderr)
        raise SmokeFailure(label)
    print(f"PASS - {label}")


def contains_description(value: object) -> bool:
    if isinstance(value, dict):
        return "description" in value or any(
            contains_description(item) for item in value.values()
        )
    if isinstance(value, list):
        return any(contains_description(item) for item in value)
    return False


def is_allergen_conflict_response(response: httpx.Response) -> bool:
    if response.status_code != 409:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    detail = body.get("detail") if isinstance(body, dict) else None
    return (
        isinstance(detail, str)
        and detail.startswith("Dish ")
        and detail.endswith(
            " is incompatible with the saved dietary restrictions."
        )
    )


def tool_result_data(result) -> dict:
    if result.is_error:
        raise SmokeFailure("MCP restaurant/menu tool returned an error")
    content = result.structured_content
    if content is None:
        text_items = [
            item.text for item in result.content if hasattr(item, "text")
        ]
        content = json.loads(text_items[0]) if text_items else {}
    if isinstance(content, dict) and set(content) == {"result"}:
        content = content["result"]
    if not isinstance(content, dict):
        raise SmokeFailure("MCP tool response had an unexpected shape")
    return content


async def check_mcp(base_url: str, token: str, city: str) -> None:
    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=20,
        trust_env=False,
    ) as http_client:
        async with streamable_http_client(
            f"{base_url}/mcp",
            http_client=http_client,
            terminate_on_close=False,
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                initialized = await session.initialize()
                check(
                    "MCP initialize",
                    initialized.server_info.name == "twiggy-genie-commerce",
                )
                listed = await session.list_tools()
                check(
                    "MCP tools/list",
                    {tool.name for tool in listed.tools} == EXPECTED_TOOLS,
                )

                search = await session.call_tool(
                    "search_restaurants",
                    {"city": city, "limit": 5},
                )
                results = tool_result_data(search)
                restaurants = results.get("items")
                check(
                    "MCP restaurant output omits description",
                    isinstance(restaurants, list)
                    and bool(restaurants)
                    and not contains_description(results),
                )
                restaurant_id = restaurants[0].get("id")
                check(
                    "MCP restaurant result has an ID",
                    isinstance(restaurant_id, str) and bool(restaurant_id),
                )
                menu_result = await session.call_tool(
                    "get_menu",
                    {"restaurant_id": restaurant_id},
                )
                menu = tool_result_data(menu_result)
                items = menu.get("items")
                check(
                    "MCP menu output omits description",
                    isinstance(items, list) and not contains_description(menu),
                )


def _base_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
        httpx.URL(value)
    except (ValueError, httpx.InvalidURL):
        raise argparse.ArgumentTypeError(
            "Base URL must be a valid HTTP(S) origin."
        ) from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or not hostname
        or any(character.isspace() for character in hostname)
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise argparse.ArgumentTypeError(
            "Base URL must be an HTTP(S) origin without credentials or a path."
        )
    if port is not None and not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("Base URL port must be between 1 and 65535.")
    if parsed.scheme == "http":
        normalized_host = hostname.casefold()
        if normalized_host.endswith("."):
            normalized_host = normalized_host[:-1]
        try:
            address = ipaddress.ip_address(normalized_host)
            normalized_host = address.compressed
        except ValueError:
            pass
        if normalized_host not in {"localhost", "127.0.0.1", "::1"}:
            raise argparse.ArgumentTypeError(
                "HTTP is allowed only for localhost, 127.0.0.1, or ::1."
            )
    return value.rstrip("/")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Smoke-test a Twiggy Genie backend without placing or canceling orders. "
            "Requires an officially seeded database."
        )
    )
    parser.add_argument(
        "--base-url",
        type=_base_url,
        default="http://127.0.0.1:8000",
        help="Backend HTTP(S) origin (default: http://127.0.0.1:8000).",
    )
    parser.add_argument(
        "--city",
        default="Delhi",
        help="Seeded dataset city for the temporary evaluation profile.",
    )
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args(argv)

    try:
        with httpx.Client(
            base_url=args.base_url,
            timeout=args.timeout,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            health = client.get("/health")
            health_body = health.json() if health.status_code == 200 else {}
            check(
                "health liveness",
                health.status_code == 200 and health_body.get("status") == "ok",
            )

            token_response = client.post(
                "/api/eval/token",
                json={
                    "diet": "nonveg",
                    "allergens": ["soy"],
                    "city": args.city,
                    "budget": 500,
                },
            )
            token_body = (
                token_response.json() if token_response.status_code == 200 else {}
            )
            access_token = token_body.get("access_token")
            token_alias = token_body.get("token")
            check(
                "evaluation token response",
                isinstance(access_token, str)
                and bool(access_token)
                and token_alias == access_token,
            )
            client.headers["Authorization"] = f"Bearer {access_token}"

            restaurants_response = client.get(
                "/api/restaurants",
                params={"city": args.city, "limit": 20},
            )
            restaurants_body = (
                restaurants_response.json()
                if restaurants_response.status_code == 200
                else {}
            )
            restaurants = restaurants_body.get("items")
            check(
                "REST restaurant output omits description",
                isinstance(restaurants, list)
                and bool(restaurants)
                and not contains_description(restaurants_body),
            )

            restaurant_id = restaurants[0].get("id")
            menu_response = client.get(
                f"/api/restaurants/{restaurant_id}/menu",
            )
            menu_body = menu_response.json() if menu_response.status_code == 200 else {}
            menu_items = menu_body.get("items")
            check(
                "REST menu output omits description",
                isinstance(menu_items, list)
                and bool(menu_items)
                and not contains_description(menu_body),
            )

            blocked_add = client.post(
                "/api/cart/items",
                json={
                    "restaurant_id": "R003",
                    "dish_id": "D0051",
                    "quantity": 1,
                },
            )
            check(
                "soy-allergen dish add rejected safely",
                is_allergen_conflict_response(blocked_add),
            )

        asyncio.run(check_mcp(args.base_url, access_token, args.city))
    except SmokeFailure:
        return 1
    except Exception as exc:
        print(
            f"FAIL - smoke request ({type(exc).__name__}); details withheld",
            file=sys.stderr,
        )
        return 1

    print(
        "NOTE - the evaluation-token endpoint persists a temporary user profile; "
        "this smoke test does not place or cancel orders."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
