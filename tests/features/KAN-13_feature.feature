@cloud
Feature: KAN-13 backend and worker Lambda cloud flow for KAN-13
  Verify API + Lambda + SQS + S3 + DynamoDB integration behavior via terminal outcomes and evidence trails.

  Scenario: Upload init success
    Given deployment manifest is loaded
    And a unique cloud run token is prepared
    When the client initializes an upload job
    Then the last API response status is 200
    And upload init returned a job id and upload metadata

  Scenario: Upload file success
    Given deployment manifest is loaded
    And a unique cloud run token is prepared
    And an initialized upload job exists
    When the client uploads csv content for the job
    Then the last API response status is 200

  Scenario: Start job success
    Given an uploaded job exists
    When the client starts the job
    Then the last API response status is 202

  Scenario: Terminal outcome with lifecycle evidence
    Given an uploaded and started job exists
    And the job status eventually includes "COMPLETED"
    When the client retrieves job status
    Then the status response includes created_at and updated_at
    And the status response includes queued_at and processing_started_at evidence

  Scenario: Results and summary retrieval
    Given a completed job exists
    When the client retrieves job summary and results
    Then the summary response is successful
    And the results response is successful

  Scenario: Job status endpoint reflects lifecycle evidence
    Given a completed job exists
    When the client retrieves job status
    Then the status response includes created_at and updated_at
    And the status response includes queued_at and processing_started_at evidence

  Scenario: List jobs endpoint includes recent run
    Given a completed job exists
    When the client lists jobs
    Then the job list contains the current job id

  Scenario: Negative start before upload returns 409
    Given an initialized upload job exists
    When the client starts the job without uploading a file
    Then the start request fails with a client error status

  Scenario: Negative unknown job id returns 404
    When the client retrieves status for unknown job id
    Then the last API response status is 404

  Scenario: Data integrity checks for S3 and DynamoDB
    Given a completed job exists
    Then processed output files exist in S3
    And result index rows exist in DynamoDB
