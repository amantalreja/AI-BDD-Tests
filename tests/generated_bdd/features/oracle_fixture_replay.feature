@cloud
Feature: Generated BDD replay of available oracle fixture input
  Verify that an available checked-out fixture input can pass through the deployed BDD workflow.

  Scenario: Available oracle fixture input produces expected outputs
    Given deployment manifest is loaded for oracle fixture replay
    And an available oracle fixture input file is configured
    When the client submits the oracle fixture through the BDD workflow
    Then the oracle fixture job completes successfully
    And the API results match the oracle fixture expected rows
    And the output CSV matches the oracle fixture expected rows
    And the summary matches the oracle fixture expected rollups
