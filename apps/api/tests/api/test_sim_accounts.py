"""Accounts for simulated users: created verified with a working session, and removed without touching real ones."""
import json
import os

import pytest
from fastapi.testclient import TestClient

from kairo.api import sim_accounts
from kairo.api.app import app
from kairo.storage.store import pm_dir
from kairo.storage.user_store import create_user, get_session_user, get_user_by_email, init_users_db


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    init_users_db(str(tmp_path))
    return str(tmp_path)


def test_create_makes_verified_accounts_whose_session_signs_in(data_dir):
    accounts = sim_accounts.create_sim_accounts(data_dir, 3)

    assert [a["email"] for a in accounts] == ["sim-01@sim.invalid", "sim-02@sim.invalid", "sim-03@sim.invalid"]
    for account in accounts:
        user = get_session_user(data_dir, account["session_token"])
        assert user is not None and user.id == account["user_id"] and not user.is_demo


def test_the_session_reaches_the_api(data_dir, monkeypatch):
    monkeypatch.setenv("GOOGLE_CALENDAR_BACKGROUND_SYNC_SECONDS", "0")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    [account] = sim_accounts.create_sim_accounts(data_dir, 1)
    with TestClient(app) as client:
        client.cookies.set("kairo_session", account["session_token"])
        response = client.get("/auth/me")
    assert response.status_code == 200
    assert response.json()["email"] == "sim-01@sim.invalid"


def test_create_refuses_a_sim_address_someone_already_registered(data_dir):
    create_user(data_dir, "sim-02@sim.invalid", "someone-elses-password", "Not a sim")

    with pytest.raises(sim_accounts.SimAccountError, match="sim-02@sim.invalid"):
        sim_accounts.create_sim_accounts(data_dir, 3)

    assert get_user_by_email(data_dir, "sim-01@sim.invalid") is None


def test_create_can_continue_numbering(data_dir):
    sim_accounts.create_sim_accounts(data_dir, 2)
    more = sim_accounts.create_sim_accounts(data_dir, 2, first=3)
    assert [a["email"] for a in more] == ["sim-03@sim.invalid", "sim-04@sim.invalid"]


@pytest.mark.parametrize("count", [0, sim_accounts.MAX_ACCOUNTS + 1])
def test_create_refuses_an_unreasonable_count(data_dir, count):
    with pytest.raises(sim_accounts.SimAccountError):
        sim_accounts.create_sim_accounts(data_dir, count)


def test_delete_removes_sim_accounts_and_their_data_but_not_real_ones(data_dir):
    real = create_user(data_dir, "person@example.com", "long-test-passphrase", "Person")
    lookalike = create_user(data_dir, "sim-01@sim.invalid.example.com", "long-test-passphrase", "Lookalike")
    accounts = sim_accounts.create_sim_accounts(data_dir, 2)
    for user_id in (real.id, accounts[0]["user_id"]):
        os.makedirs(pm_dir(user_id, data_dir), exist_ok=True)

    deleted = sim_accounts.delete_sim_accounts(data_dir)

    assert sorted(u.email for u in deleted) == ["sim-01@sim.invalid", "sim-02@sim.invalid"]
    assert sim_accounts.list_sim_accounts(data_dir) == []
    assert not os.path.exists(pm_dir(accounts[0]["user_id"], data_dir))
    assert get_session_user(data_dir, accounts[0]["session_token"]) is None
    assert get_user_by_email(data_dir, real.email) is not None
    assert get_user_by_email(data_dir, lookalike.email) is not None
    assert os.path.exists(pm_dir(real.id, data_dir))


def test_cli_delete_without_yes_deletes_nothing(data_dir, capsys):
    assert sim_accounts.main(["create", "--count", "2"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(lines) == 2 and all(line["session_token"] for line in lines)

    assert sim_accounts.main(["delete"]) == 0
    assert len(sim_accounts.list_sim_accounts(data_dir)) == 2

    assert sim_accounts.main(["delete", "--yes"]) == 0
    assert sim_accounts.list_sim_accounts(data_dir) == []
