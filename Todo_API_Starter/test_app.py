from datetime import date

import pytest

import dates
from app import create_app


@pytest.fixture
def client():
    return create_app().test_client()


def test_create_todo(client):
    response = client.post("/todos", json={"title": "Write README", "due_date": "2026-12-05"})
    assert response.status_code == 201
    body = response.get_json()
    assert body["title"] == "Write README"
    assert body["done"] is False
    assert body["due_date"] == "2026-12-05"


def test_create_todo_without_due_date(client):
    response = client.post("/todos", json={"title": "No rush"})
    assert response.status_code == 201
    assert response.get_json()["due_date"] is None


def test_create_todo_rejects_invalid_due_date(client):
    response = client.post("/todos", json={"title": "Bad date", "due_date": "12/05/2026"})
    assert response.status_code == 400


def test_create_todo_requires_title(client):
    response = client.post("/todos", json={"title": "   "})
    assert response.status_code == 400


def test_get_missing_todo_returns_404(client):
    assert client.get("/todos/999").status_code == 404


def test_mark_todo_done(client):
    todo_id = client.post("/todos", json={"title": "Ship it"}).get_json()["id"]
    response = client.patch(f"/todos/{todo_id}", json={"done": True})
    assert response.get_json()["done"] is True


def test_update_due_date(client):
    todo_id = client.post("/todos", json={"title": "Plan trip"}).get_json()["id"]
    response = client.patch(f"/todos/{todo_id}", json={"due_date": "2027-01-15"})
    assert response.status_code == 200
    assert response.get_json()["due_date"] == "2027-01-15"
    assert client.get(f"/todos/{todo_id}").get_json()["due_date"] == "2027-01-15"


def test_clear_due_date(client):
    todo_id = client.post(
        "/todos", json={"title": "Plan trip", "due_date": "2027-01-15"}
    ).get_json()["id"]
    response = client.patch(f"/todos/{todo_id}", json={"due_date": None})
    assert response.status_code == 200
    assert response.get_json()["due_date"] is None


def test_update_rejects_invalid_due_date(client):
    todo_id = client.post(
        "/todos", json={"title": "Plan trip", "due_date": "2027-01-15"}
    ).get_json()["id"]
    response = client.patch(f"/todos/{todo_id}", json={"due_date": "not a date"})
    assert response.status_code == 400
    assert client.get(f"/todos/{todo_id}").get_json()["due_date"] == "2027-01-15"


def test_filter_by_done(client):
    first = client.post("/todos", json={"title": "A"}).get_json()["id"]
    client.post("/todos", json={"title": "B"})
    client.patch(f"/todos/{first}", json={"done": True})

    open_todos = client.get("/todos?done=false").get_json()
    assert [t["title"] for t in open_todos] == ["B"]


def test_delete_todo(client):
    todo_id = client.post("/todos", json={"title": "Temp"}).get_json()["id"]
    assert client.delete(f"/todos/{todo_id}").status_code == 204
    assert client.get(f"/todos/{todo_id}").status_code == 404


def test_filter_by_created_after(client, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2025, 12, 31))
    client.post("/todos", json={"title": "Old"})
    monkeypatch.setattr(dates, "today", lambda: date(2026, 2, 2))
    client.post("/todos", json={"title": "New"})

    recent = client.get("/todos?created_after=2026-01-01").get_json()
    assert [t["title"] for t in recent] == ["New"]


def test_parse_date():
    assert dates.parse_date("2026-01-01") == date(2026, 1, 1)


def test_list_overdue_todos(client, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2026, 11, 16))
    client.post("/todos", json={"title": "Late", "due_date": "2026-11-10"})
    client.post("/todos", json={"title": "Due today", "due_date": "2026-11-16"})
    client.post("/todos", json={"title": "Upcoming", "due_date": "2026-12-01"})
    client.post("/todos", json={"title": "No due date"})
    done_id = client.post(
        "/todos", json={"title": "Late but done", "due_date": "2026-11-01"}
    ).get_json()["id"]
    client.patch(f"/todos/{done_id}", json={"done": True})

    response = client.get("/todos/overdue")
    assert response.status_code == 200
    overdue = response.get_json()
    assert [t["title"] for t in overdue] == ["Late"]
    assert overdue[0]["due_date"] == "2026-11-10"


def test_list_overdue_todos_empty(client):
    response = client.get("/todos/overdue")
    assert response.status_code == 200
    assert response.get_json() == []
