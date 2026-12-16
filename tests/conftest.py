import pytest
from fastapi.testclient import TestClient
from app import main


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test-wallet.db"
    monkeypatch.setattr(main, "DB_PATH", str(db_file))
    main.initialize_database()
    with TestClient(main.app) as test_client:
        yield test_client
