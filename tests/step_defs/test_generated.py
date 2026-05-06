"""pytest-bdd step definitions for Bank Account Deposit and Withdrawal feature."""

from __future__ import annotations

import sys
import os

# Ensure the project root is on sys.path so 'app' package is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import pytest
from pytest_bdd import given, when, then, scenarios, parsers

from app.target_code import BankAccount

# Bind all scenarios from the feature file
scenarios("../features/generated.feature")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def context():
    """Shared mutable context dict passed between steps."""
    return {}


# ---------------------------------------------------------------------------
# Given steps
# ---------------------------------------------------------------------------

@given(
    parsers.parse("I create a bank account with a starting balance of {balance:d}"),
    target_fixture="context",
)
def create_account_with_balance(balance):
    ctx = {}
    ctx["account"] = BankAccount(starting_balance=balance)
    ctx["error"] = None
    return ctx


@given(
    parsers.parse("I have a bank account with a balance of {balance:d}"),
    target_fixture="context",
)
def have_account_with_balance(balance):
    ctx = {}
    ctx["account"] = BankAccount(starting_balance=balance)
    ctx["error"] = None
    return ctx


# ---------------------------------------------------------------------------
# When steps
# ---------------------------------------------------------------------------

@when(parsers.parse("I deposit {amount:d} into the account"))
def deposit_into_account(context, amount):
    context["account"].deposit(amount)


@when(parsers.parse("I withdraw {amount:d} from the account"))
def withdraw_from_account(context, amount):
    context["account"].withdraw(amount)


@when(parsers.parse("I attempt to withdraw {amount:d} from the account"))
def attempt_withdraw_insufficient(context, amount):
    try:
        context["account"].withdraw(amount)
        context["error"] = None
    except ValueError as exc:
        context["error"] = exc


@when("I request the current balance")
def request_current_balance(context):
    context["returned_balance"] = context["account"].get_balance()


# ---------------------------------------------------------------------------
# Then steps
# ---------------------------------------------------------------------------

@then(parsers.parse("the account balance should be {expected:d}"))
def account_balance_should_be(context, expected):
    assert context["account"].get_balance() == float(expected), (
        f"Expected balance {expected}, got {context['account'].get_balance()}"
    )


@then("an insufficient funds error should be raised")
def insufficient_funds_error_raised(context):
    assert context["error"] is not None, "Expected a ValueError but none was raised."
    assert "Insufficient funds" in str(context["error"]), (
        f"Unexpected error message: {context['error']}"
    )


@then(parsers.parse("the returned balance should be {expected:d}"))
def returned_balance_should_be(context, expected):
    assert context["returned_balance"] == float(expected), (
        f"Expected returned balance {expected}, got {context['returned_balance']}"
    )
