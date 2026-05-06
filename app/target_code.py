"""Target application code under test."""

from __future__ import annotations


class BankAccount:
    """Simple bank account domain model for deposit/withdraw workflows."""

    def __init__(self, starting_balance: float = 0.0) -> None:
        if starting_balance < 0:
            raise ValueError("Starting balance cannot be negative.")
        self._balance = float(starting_balance)

    def deposit(self, amount: float) -> float:
        if amount <= 0:
            raise ValueError("Deposit amount must be greater than zero.")
        self._balance += float(amount)
        return self._balance

    def withdraw(self, amount: float) -> float:
        if amount <= 0:
            raise ValueError("Withdrawal amount must be greater than zero.")
        if amount > self._balance:
            raise ValueError("Insufficient funds.")
        self._balance -= float(amount)
        return self._balance

    def get_balance(self) -> float:
        return self._balance
