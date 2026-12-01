import pytest

from hesl.permissions import ALL, USERS, filter_ledger, visible_departments


def test_known_users_from_policy_sheet(ledger):
    assert set(USERS) == {"노헤슬", "이헤슬", "김헤슬", "박헤슬"}


def test_president_and_finance_see_everything(ledger):
    assert visible_departments(ledger, "노헤슬") is ALL
    assert visible_departments(ledger, "이헤슬") is ALL


def test_department_manager_sees_only_own_department(ledger):
    assert visible_departments(ledger, "박헤슬") == {"운영·기획부"}
    view = filter_ledger(ledger, "박헤슬")
    assert set(view.budget["사용 부서"]) == {"운영·기획부"}
    assert set(view.txns["업무 부서"]) == {"운영·기획부"}
    assert set(view.claims["요청 부서"]) == {"운영·기획부"}
    assert set(view.payments["요청 부서"]) == {"운영·기획부"}


def test_department_manager_cannot_see_company_summary(ledger):
    assert filter_ledger(ledger, "김헤슬").summary.empty
    assert not filter_ledger(ledger, "이헤슬").summary.empty


def test_full_access_view_is_unchanged(ledger):
    view = filter_ledger(ledger, "노헤슬")
    assert len(view.txns) == len(ledger.txns)


def test_error_unknown_user(ledger):
    with pytest.raises(PermissionError):
        filter_ledger(ledger, "외부인")
