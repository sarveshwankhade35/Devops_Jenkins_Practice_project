from unittest.mock import MagicMock, patch

import app


def test_liveness_returns_alive():
    response = app.app.test_client().get("/health/live")

    assert response.status_code == 200
    assert response.json == {"status": "alive"}


def test_create_issue_requires_title():
    response = app.app.test_client().post("/api/issues", json={"title": "  "})

    assert response.status_code == 400
    assert response.json == {"error": "Title is required"}


def test_create_issue_rejects_unknown_status():
    response = app.app.test_client().post(
        "/api/issues", json={"title": "Practice", "status": "Blocked"}
    )

    assert response.status_code == 400
    assert "Status" in response.json["error"]


def test_create_issue_rejects_non_object_body():
    response = app.app.test_client().post(
        "/api/issues", json=["not", "an", "object"]
    )

    assert response.status_code == 400
    assert response.json == {"error": "Request body must be a JSON object"}


def test_create_issue_returns_created_row():
    row = {
        "id": 7,
        "title": "Add deployment guide",
        "description": "",
        "status": "Open",
        "priority": "Medium",
        "assignee": "",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    connection = MagicMock()
    connection.execute.return_value.fetchone.return_value = row

    with patch.object(app, "get_connection") as get_connection:
        get_connection.return_value.__enter__.return_value = connection
        response = app.app.test_client().post(
            "/api/issues", json={"title": " Add deployment guide "}
        )

    assert response.status_code == 201
    assert response.json["id"] == 7
    assert response.json["title"] == "Add deployment guide"
