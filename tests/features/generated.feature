Feature: Bank Account Deposit and Withdrawal
  As a bank customer
  I want software that can manage bank account deposit and withdrawal operations safely

  Scenario: Account can be created with a starting balance
    Given I create a bank account with a starting balance of 100
    Then the account balance should be 100

  Scenario: Deposit increases balance for positive amounts
    Given I have a bank account with a balance of 100
    When I deposit 50 into the account
    Then the account balance should be 150

  Scenario: Withdraw decreases balance when sufficient funds exist
    Given I have a bank account with a balance of 100
    When I withdraw 40 from the account
    Then the account balance should be 60

  Scenario: Withdraw raises an error when funds are insufficient
    Given I have a bank account with a balance of 30
    When I attempt to withdraw 100 from the account
    Then an insufficient funds error should be raised

  Scenario: Get balance returns the current balance
    Given I have a bank account with a balance of 200
    When I request the current balance
    Then the returned balance should be 200
