"""
Tests for restocking API endpoints.
"""
import re
from datetime import datetime, timedelta

import pytest


class TestRestockingRecommendations:
    """Test suite for GET /api/restocking/recommendations."""

    def test_zero_budget_returns_empty(self, client):
        """Test that a zero budget yields no recommendations."""
        response = client.get("/api/restocking/recommendations?budget=0")
        assert response.status_code == 200

        data = response.json()
        assert data["budget"] == 0
        assert data["recommendations"] == []
        assert data["total_cost"] == 0
        assert data["remaining_budget"] == 0
        assert data["lead_time_days"] == 0

    def test_large_budget_includes_all_items(self, client):
        """Test that a very large budget recommends every forecast item."""
        response = client.get("/api/restocking/recommendations?budget=10000000")
        assert response.status_code == 200

        data = response.json()
        recs = data["recommendations"]
        assert len(recs) > 0

        for rec in recs:
            assert "item_sku" in rec
            assert "item_name" in rec
            assert rec["recommended_qty"] > 0
            assert rec["unit_cost"] > 0
            assert abs(rec["line_total"] - rec["unit_cost"] * rec["recommended_qty"]) < 0.01
            assert rec["lead_time_days"] >= 0

        assert data["total_cost"] <= data["budget"]
        assert abs(data["remaining_budget"] - (data["budget"] - data["total_cost"])) < 0.01
        assert data["lead_time_days"] == max(r["lead_time_days"] for r in recs)

    def test_increasing_trend_prioritized(self, client):
        """Test that increasing-trend items are recommended before stable/decreasing."""
        response = client.get("/api/restocking/recommendations?budget=10000000")
        assert response.status_code == 200

        recs = response.json()["recommendations"]
        trend_rank = {"increasing": 0, "stable": 1, "decreasing": 2}
        ranks = [trend_rank[r["trend"]] for r in recs]
        assert ranks == sorted(ranks)

    def test_total_cost_never_exceeds_budget(self, client):
        """Test that recommendations respect the budget ceiling."""
        for budget in (5000, 25000, 75000):
            response = client.get(f"/api/restocking/recommendations?budget={budget}")
            assert response.status_code == 200
            data = response.json()
            assert data["total_cost"] <= budget + 0.01


class TestRestockingOrders:
    """Test suite for POST/GET /api/restocking/orders."""

    def test_create_order_requires_items(self, client):
        """Test that creating an order with no items returns 400."""
        response = client.post(
            "/api/restocking/orders",
            json={"budget": 1000, "items": [], "lead_time_days": 5},
        )
        assert response.status_code == 400

    def test_create_and_list_order(self, client):
        """Test creating a restock order and retrieving it via list."""
        recs_resp = client.get("/api/restocking/recommendations?budget=50000")
        recs_data = recs_resp.json()
        assert len(recs_data["recommendations"]) > 0

        items = [
            {
                "item_sku": r["item_sku"],
                "item_name": r["item_name"],
                "quantity": r["recommended_qty"],
                "unit_cost": r["unit_cost"],
                "line_total": r["line_total"],
            }
            for r in recs_data["recommendations"]
        ]

        create_resp = client.post(
            "/api/restocking/orders",
            json={
                "budget": 50000,
                "items": items,
                "lead_time_days": recs_data["lead_time_days"],
            },
        )
        assert create_resp.status_code == 201

        order = create_resp.json()
        assert re.match(r"^RST-\d{4}-\d{4}$", order["order_number"])
        assert order["status"] == "Submitted"
        assert order["lead_time_days"] == recs_data["lead_time_days"]
        assert abs(order["total_cost"] - sum(i["line_total"] for i in items)) < 0.01

        submitted = datetime.fromisoformat(order["submitted_at"])
        expected = datetime.strptime(order["expected_arrival"], "%Y-%m-%d").date()
        assert expected == (submitted + timedelta(days=order["lead_time_days"])).date()

        list_resp = client.get("/api/restocking/orders")
        assert list_resp.status_code == 200
        all_orders = list_resp.json()
        assert any(o["order_number"] == order["order_number"] for o in all_orders)
