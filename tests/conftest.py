"""Pytest fixtures for DeployEase automated test suite."""

import pytest

from app import create_app
from app.extensions import db
from app.models import User


@pytest.fixture
def app():
    application = create_app("testing")
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def admin_user(app):
    user = User(name="Admin User", email="admin@deployease.test", role="admin", is_active=True)
    user.set_password("AdminPass123")
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def dev_user(app):
    user = User(name="Dev User", email="dev@deployease.test", role="developer", is_active=True)
    user.set_password("DevPass123")
    db.session.add(user)
    db.session.commit()
    return user


def login_as(client, email: str, password: str):
    return client.post(
        "/login",
        data={"email": email, "password": password},
        follow_redirects=True,
    )
