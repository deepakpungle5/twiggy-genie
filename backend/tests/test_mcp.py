import asyncio
import json
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx2
import jwt
import pytest
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR, settings
from app.core.database import create_database_schema, get_engine
from app.core.security import create_access_token
from app.models import (
    Cart,
    Dish,
    Order,
    OrderPreviewConfirmation,
    Restaurant,
    User,
)


@pytest.fixture(scope="session")
def remote_mcp_url() -> str:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "error",
        ],
        cwd=BACKEND_DIR,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        import httpx

        for _ in range(60):
            if process.poll() is not None:
                raise RuntimeError("The MCP integration server exited during startup.")
            try:
                response = httpx.get(f"{base_url}/health", timeout=1)
                if response.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.25)
        else:
            raise RuntimeError("The MCP integration server did not become ready.")
        yield f"{base_url}/mcp"
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


@pytest.fixture
def mcp_data() -> dict[str, object]:
    engine = get_engine()
    create_database_schema()
    user_id = uuid4()
    other_user_id = uuid4()
    restaurant = Restaurant(
        name=f"MCP Test Restaurant {user_id}",
        city="Pune",
        cuisine="South Indian",
        rating=Decimal("4.6"),
        is_open=True,
        delivery_fee=Decimal("35.00"),
    )
    other_restaurant = Restaurant(
        name=f"MCP Other Restaurant {user_id}",
        city="Mumbai",
        cuisine="Chinese",
        rating=Decimal("4.1"),
        is_open=True,
    )
    with Session(engine) as db:
        db.add_all(
            [
                User(id=user_id, diet="veg", allergens=[], city="Pune", budget=500),
                User(id=other_user_id, diet="veg", allergens=[], city="Pune", budget=500),
                restaurant,
                other_restaurant,
            ]
        )
        db.flush()
        dish = Dish(
            restaurant_id=restaurant.id,
            name="MCP Test Dosa",
            category="Main",
            veg_type="veg",
            jain_friendly=True,
            spice_level=1,
            allergens=[],
            price=Decimal("125.00"),
            prep_minutes=14,
            rating=Decimal("4.5"),
            available=True,
        )
        second_dish = Dish(
            restaurant_id=restaurant.id,
            name="MCP Test Lemon Rice",
            category="Main",
            veg_type="veg",
            jain_friendly=True,
            spice_level=1,
            allergens=[],
            price=Decimal("90.00"),
            prep_minutes=10,
            available=True,
        )
        other_dish = Dish(
            restaurant_id=other_restaurant.id,
            name="MCP Other Restaurant Dish",
            veg_type="veg",
            jain_friendly=True,
            spice_level=1,
            allergens=[],
            price=Decimal("80.00"),
            prep_minutes=10,
            available=True,
        )
        db.add_all([dish, second_dish, other_dish])
        db.commit()
        data: dict[str, object] = {
            "user_id": user_id,
            "other_user_id": other_user_id,
            "restaurant_id": restaurant.id,
            "other_restaurant_id": other_restaurant.id,
            "dish_id": dish.id,
            "second_dish_id": second_dish.id,
            "other_dish_id": other_dish.id,
        }
    data["token"] = create_access_token(user_id)
    data["other_token"] = create_access_token(other_user_id)
    data["engine"] = engine
    yield data
    with Session(engine) as db:
        for order in db.scalars(
            select(Order).where(
                Order.user_id.in_([user_id, other_user_id])
            )
        ).all():
            db.delete(order)
        for cart in db.scalars(
            select(Cart).where(Cart.user_id.in_([user_id, other_user_id]))
        ).all():
            db.delete(cart)
        db.flush()
        for dish_row in db.scalars(
            select(Dish).where(
                Dish.restaurant_id.in_([restaurant.id, other_restaurant.id])
            )
        ).all():
            db.delete(dish_row)
        db.delete(restaurant)
        db.delete(other_restaurant)
        db.delete(db.get(User, user_id))
        db.delete(db.get(User, other_user_id))
        db.commit()


def _result_content(result) -> dict:
    if result.is_error:
        message = "\n".join(
            item.text for item in result.content if hasattr(item, "text")
        )
        raise AssertionError(f"MCP tool call failed: {message}")
    content = result.structured_content
    if content is None:
        text_items = [item.text for item in result.content if hasattr(item, "text")]
        content = json.loads(text_items[0]) if text_items else {}
    if "result" in content and len(content) == 1:
        return content["result"]
    return content


async def _with_mcp_session(url: str, token: str, operation):
    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=20,
        trust_env=False,
    ) as http_client:
        async with streamable_http_client(
            url, http_client=http_client, terminate_on_close=False
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                initialized = await session.initialize()
                return await operation(session, initialized)





def test_real_mcp_protocol_lists_and_executes_all_eight_tools(
    remote_mcp_url: str, mcp_data: dict[str, object]
) -> None:
    async def workflow(session: ClientSession, initialized):
        listed = await session.list_tools()
        names = {tool.name for tool in listed.tools}
        assert names == {
            "search_restaurants",
            "get_menu",
            "add_to_cart",
            "view_cart",
            "preview_order",
            "place_order",
            "track_order",
            "cancel_order",
        }
        assert initialized.server_info.name == "twiggy-genie-commerce"

        restaurants = await session.call_tool(
            "search_restaurants",
            {
                "city": "Pune",
                "search": f"MCP Test Restaurant {mcp_data['user_id']}",
                "limit": 10,
            },
        )
        assert not restaurants.is_error
        found = _result_content(restaurants)
        assert any(
            row["id"] == str(mcp_data["restaurant_id"]) for row in found["items"]
        ), found
        assert all(row["city"] == "Pune" for row in found["items"])

        menu = await session.call_tool(
            "get_menu", {"restaurant_id": str(mcp_data["restaurant_id"])}
        )
        assert not menu.is_error
        assert _result_content(menu)["items"][0]["price"] in (125, "125.00", 125.0)

        added = await session.call_tool(
            "add_to_cart",
            {
                "restaurant_id": str(mcp_data["restaurant_id"]),
                "dish_id": str(mcp_data["dish_id"]),
                "quantity": 2,
            },
        )
        assert not added.is_error
        assert _result_content(added)["subtotal"] in (250, "250.00", 250.0)

        cart = await session.call_tool("view_cart")
        cart_data = _result_content(cart)
        assert not cart.is_error
        assert cart_data["items"][0]["quantity"] == 2
        assert cart_data["delivery_fee"] in (35, "35.00", 35.0)
        assert cart_data["total"] in (285, "285.00", 285.0)

        preview = await session.call_tool("preview_order")
        preview_data = _result_content(preview)
        assert not preview.is_error
        assert len(preview_data["confirmation_id"]) >= 40
        assert preview_data["total_amount"] in (285, "285.00", 285.0)

        placed = await session.call_tool(
            "place_order", {"confirmation_id": preview_data["confirmation_id"]}
        )
        order_data = _result_content(placed)
        assert not placed.is_error
        assert order_data["status"] == "PLACED"
        assert order_data["delivery_fee"] in (35, "35.00", 35.0)

        tracked = await session.call_tool("track_order", {"order_id": order_data["id"]})
        assert not tracked.is_error
        assert _result_content(tracked)["id"] == order_data["id"]

        cancelled = await session.call_tool(
            "cancel_order", {"order_id": order_data["id"]}
        )
        assert not cancelled.is_error
        assert _result_content(cancelled)["status"] == "CANCELLED"
        return True

    assert asyncio.run(
        _with_mcp_session(remote_mcp_url, mcp_data["token"], workflow)
    )


def test_remote_mcp_rejects_missing_invalid_and_expired_tokens(
    remote_mcp_url: str, mcp_data: dict[str, object]
) -> None:
    import httpx

    expired = jwt.encode(
        {
            "sub": str(mcp_data["user_id"]),
            "iat": datetime.now(UTC) - timedelta(hours=2),
            "exp": datetime.now(UTC) - timedelta(hours=1),
        },
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    for headers in ({}, {"Authorization": "Bearer invalid"}, {"Authorization": f"Bearer {expired}"}):
        response = httpx.get(remote_mcp_url, headers=headers, timeout=10)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"


def test_remote_mcp_rejects_invalid_ids_and_quantities(
    remote_mcp_url: str, mcp_data: dict[str, object]
) -> None:
    async def workflow(session: ClientSession, _):
        invalid_restaurant = await session.call_tool(
            "get_menu", {"restaurant_id": "not-a-restaurant"}
        )
        assert invalid_restaurant.is_error
        invalid_dish = await session.call_tool(
            "add_to_cart",
            {
                "restaurant_id": str(mcp_data["restaurant_id"]),
                "dish_id": "not-a-dish",
                "quantity": 1,
            },
        )
        assert invalid_dish.is_error
        invalid_quantity = await session.call_tool(
            "add_to_cart",
            {
                "restaurant_id": str(mcp_data["restaurant_id"]),
                "dish_id": str(mcp_data["dish_id"]),
                "quantity": 0,
            },
        )
        assert invalid_quantity.is_error
        invalid_confirmation = await session.call_tool(
            "place_order", {"confirmation_id": "not-a-valid-confirmation"}
        )
        assert invalid_confirmation.is_error

    asyncio.run(
        _with_mcp_session(remote_mcp_url, mcp_data["token"], workflow)
    )


def test_remote_mcp_enforces_cart_and_order_ownership(
    remote_mcp_url: str, mcp_data: dict[str, object]
) -> None:
    async def owner_workflow(session: ClientSession, _):
        await session.call_tool(
            "add_to_cart",
            {
                "restaurant_id": str(mcp_data["restaurant_id"]),
                "dish_id": str(mcp_data["dish_id"]),
                "quantity": 1,
            },
        )
        preview = await session.call_tool("preview_order")
        preview_data = _result_content(preview)
        placed = await session.call_tool(
            "place_order", {"confirmation_id": preview_data["confirmation_id"]}
        )
        return _result_content(placed)["id"]

    order_id = asyncio.run(
        _with_mcp_session(remote_mcp_url, mcp_data["token"], owner_workflow)
    )

    async def other_user_workflow(session: ClientSession, _):
        cart = await session.call_tool("view_cart")
        assert _result_content(cart)["items"] == []
        track = await session.call_tool("track_order", {"order_id": order_id})
        assert track.is_error
        cancel = await session.call_tool("cancel_order", {"order_id": order_id})
        assert cancel.is_error
        return True

    assert asyncio.run(
        _with_mcp_session(remote_mcp_url, mcp_data["other_token"], other_user_workflow)
    )


def test_remote_mcp_confirmation_expires_and_is_bound_to_user_and_cart(
    remote_mcp_url: str, mcp_data: dict[str, object]
) -> None:
    async def create_preview(session: ClientSession, _):
        await session.call_tool(
            "add_to_cart",
            {
                "restaurant_id": str(mcp_data["restaurant_id"]),
                "dish_id": str(mcp_data["dish_id"]),
                "quantity": 1,
            },
        )
        preview = await session.call_tool("preview_order")
        return _result_content(preview)["confirmation_id"]

    confirmation_id = asyncio.run(
        _with_mcp_session(remote_mcp_url, mcp_data["token"], create_preview)
    )

    async def wrong_user_call(session: ClientSession, _):
        result = await session.call_tool(
            "place_order", {"confirmation_id": confirmation_id}
        )
        assert result.is_error

    asyncio.run(
        _with_mcp_session(remote_mcp_url, mcp_data["other_token"], wrong_user_call)
    )

    digest = __import__("hashlib").sha256(confirmation_id.encode()).hexdigest()
    with Session(mcp_data["engine"]) as db:
        confirmation = db.scalar(
            select(OrderPreviewConfirmation).where(
                OrderPreviewConfirmation.confirmation_hash == digest
            )
        )
        assert confirmation is not None
        confirmation.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()

    async def expired_call(session: ClientSession, _):
        result = await session.call_tool(
            "place_order", {"confirmation_id": confirmation_id}
        )
        assert result.is_error

    asyncio.run(_with_mcp_session(remote_mcp_url, mcp_data["token"], expired_call))


def test_remote_mcp_cart_change_invalidates_confirmation(
    remote_mcp_url: str, mcp_data: dict[str, object]
) -> None:
    async def workflow(session: ClientSession, _):
        await session.call_tool(
            "add_to_cart",
            {
                "restaurant_id": str(mcp_data["restaurant_id"]),
                "dish_id": str(mcp_data["dish_id"]),
                "quantity": 1,
            },
        )
        preview = await session.call_tool("preview_order")
        confirmation_id = _result_content(preview)["confirmation_id"]
        await session.call_tool(
            "add_to_cart",
            {
                "restaurant_id": str(mcp_data["restaurant_id"]),
                "dish_id": str(mcp_data["second_dish_id"]),
                "quantity": 1,
            },
        )
        placed = await session.call_tool(
            "place_order", {"confirmation_id": confirmation_id}
        )
        assert placed.is_error

    asyncio.run(_with_mcp_session(remote_mcp_url, mcp_data["token"], workflow))


def test_remote_mcp_confirmation_is_single_use_under_concurrent_placement(
    remote_mcp_url: str, mcp_data: dict[str, object]
) -> None:
    async def make_preview(session: ClientSession, _):
        await session.call_tool(
            "add_to_cart",
            {
                "restaurant_id": str(mcp_data["restaurant_id"]),
                "dish_id": str(mcp_data["dish_id"]),
                "quantity": 1,
            },
        )
        preview = await session.call_tool("preview_order")
        return _result_content(preview)["confirmation_id"]

    confirmation_id = asyncio.run(
        _with_mcp_session(remote_mcp_url, mcp_data["token"], make_preview)
    )

    async def place_once():
        async def workflow(session: ClientSession, _):
            return await session.call_tool(
                "place_order", {"confirmation_id": confirmation_id}
            )

        return await _with_mcp_session(remote_mcp_url, mcp_data["token"], workflow)

    async def concurrently_place():
        return await asyncio.gather(place_once(), place_once())

    results = asyncio.run(concurrently_place())
    assert sum(not result.is_error for result in results) == 1
    assert sum(result.is_error for result in results) == 1
    with Session(mcp_data["engine"]) as db:
        count = db.scalar(
            select(func.count()).select_from(Order).where(Order.user_id == mcp_data["user_id"])
        )
        assert count == 1
