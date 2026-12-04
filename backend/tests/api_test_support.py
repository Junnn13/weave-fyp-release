"""Legacy component tests isolate auth; full auth is tested without overrides in P4.2."""
from app.api.application import create_app as production_app
from app.api.auth_routes import require_session


def create_app(**kwargs):
    app = production_app(**kwargs)
    app.dependency_overrides[require_session] = lambda: None
    return app
