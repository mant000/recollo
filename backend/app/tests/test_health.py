from app.api.v1.status import health_check


def test_health_check() -> None:
    assert health_check() == {"status": "ok"}
