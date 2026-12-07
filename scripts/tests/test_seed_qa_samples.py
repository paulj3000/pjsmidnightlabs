import pytest
import seed_qa_samples as seed


@pytest.mark.parametrize(
    ("api", "env"),
    [
        ("http://127.0.0.1:8787", {}),
        ("http://127.0.0.1:8787", {"PML_ENVIRONMENT": "prod"}),
        ("https://abc123.execute-api.us-west-1.amazonaws.com", {"PML_ENVIRONMENT": "local"}),
        ("http://localhost.example.com:8787", {"PML_ENVIRONMENT": "local"}),
        ("http://127.0.0.1:8787/v1", {"PML_ENVIRONMENT": "test"}),
    ],
)
def test_refuses_anything_but_local_development(api, env):
    with pytest.raises(seed.SeedError):
        seed.check_target(api, env)


def test_accepts_the_local_api():
    assert seed.check_target("http://127.0.0.1:8787/", {"PML_ENVIRONMENT": "local"}) == "http://127.0.0.1:8787"
    assert seed.check_target("http://localhost:8787", {"PML_ENVIRONMENT": "test"}) == "http://localhost:8787"


def test_user_id_matches_mock_sign_in():
    assert seed.mock_user_id("Dev.User+qa@Example.com") == "mock-dev-user-qa-example-com"


def test_main_refuses_without_local_environment(monkeypatch, capsys):
    monkeypatch.delenv("PML_ENVIRONMENT", raising=False)
    assert seed.main(["--api", "http://127.0.0.1:1"]) == 1
    assert "Refusing" in capsys.readouterr().err
