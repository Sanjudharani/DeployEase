"""Authentication, password reset, and Role-Based Access Control tests."""

from tests.conftest import login_as


def test_landing_page_renders(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"DeployEase" in resp.data
    assert b"Login" in resp.data
    assert b"Register" in resp.data


def test_first_user_gets_admin_and_second_gets_developer(client):
    r1 = client.post(
        "/register",
        data={
            "name": "First Owner",
            "email": "first@example.com",
            "password": "Password123",
            "confirm_password": "Password123",
        },
        follow_redirects=True,
    )
    assert r1.status_code == 200
    assert b"Administrator privileges" in r1.data

    r2 = client.post(
        "/register",
        data={
            "name": "Second Dev",
            "email": "second@example.com",
            "password": "Password123",
            "confirm_password": "Password123",
        },
        follow_redirects=True,
    )
    assert r2.status_code == 200
    assert b"Registration successful!" in r2.data

    # Developer should be denied admin endpoints
    login_as(client, "second@example.com", "Password123")
    assert client.get("/api/admin/users").status_code == 403
    assert client.get("/api/admin/activity").status_code == 403
    assert client.get("/admin/aws").status_code == 403

    client.post("/logout")

    # Admin should access admin endpoints
    login_as(client, "first@example.com", "Password123")
    res = client.get("/api/admin/users")
    assert res.status_code == 200
    assert len(res.get_json()["users"]) == 2


def test_invalid_login_rejected(client, dev_user):
    resp = client.post(
        "/login",
        data={"email": dev_user.email, "password": "WrongPassword9"},
        follow_redirects=False,
    )
    assert resp.status_code == 401
    assert b"Invalid email or password" in resp.data


def test_password_reset_flow(client, dev_user):
    resp = client.post("/forgot-password", data={"email": dev_user.email})
    assert resp.status_code == 200
    assert b"/reset-password/" in resp.data

    # Extract preview link path
    html = resp.data.decode("utf-8")
    start = html.index("/reset-password/")
    end = html.index('"', start)
    reset_path = html[start:end]

    reset_resp = client.post(
        reset_path,
        data={"password": "NewStrongPass9", "confirm_password": "NewStrongPass9"},
        follow_redirects=True,
    )
    assert reset_resp.status_code == 200
    assert b"password has been updated" in reset_resp.data

    # Login with new password succeeds
    login_resp = client.post(
        "/login",
        data={"email": dev_user.email, "password": "NewStrongPass9"},
        follow_redirects=False,
    )
    assert login_resp.status_code == 302
    assert "/dashboard" in login_resp.headers["Location"]


def test_unauthenticated_api_redirects_or_rejects(client):
    assert client.get("/dashboard").status_code == 302
    assert client.get("/api/applications").status_code == 302
