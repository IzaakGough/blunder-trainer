from sqlalchemy import Engine, create_engine

from tests.conftest import make_client


def test_health_reports_db_unavailable_when_unreachable() -> None:
    # Port 1 on localhost refuses connections immediately.
    dead = create_engine(
        "postgresql+psycopg://x:x@127.0.0.1:1/none", connect_args={"connect_timeout": 1}
    )
    resp = make_client(dead).get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "unavailable"}


def test_health_reports_db_connected(db_engine: Engine) -> None:
    resp = make_client(db_engine).get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "connected"}


def test_openapi_exposes_health_operation() -> None:
    spec = make_client(create_engine("sqlite://")).get("/openapi.json").json()
    assert spec["paths"]["/api/health"]["get"]["operationId"] == "getHealth"
