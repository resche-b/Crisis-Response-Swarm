# Crisis Response Swarm - Environment Variables (V1 Minimal)

This document lists only the variables needed for the first vertical slice:

- `POST /scenario`
- `SimulationPlannerLambda`
- write to `SimulationMetadata` DynamoDB

Add new variables only when the next slice needs them.

## Lambda: SimulationPlannerLambda

### Required

- `SIMULATION_METADATA_TABLE`
  - Purpose: DynamoDB table name for simulation metadata records.
  - Example: `SimulationMetadata`

### Optional (recommended)

- `LOG_LEVEL`
  - Purpose: control logging verbosity.
  - Allowed: `DEBUG | INFO | WARN | ERROR`
  - Default recommendation: `INFO`

- `SCENARIO_DEFAULT_COUNTRY`
  - Purpose: fallback when country is not inferred in first slice.
  - Example: `USA`

### Optional (Agentic-first planner)

- `BEDROCK_MODEL_ID`
  - Purpose: model identifier used by planner agent calls.
  - Example: `anthropic.claude-3-5-sonnet-20241022-v2:0`

- `BEDROCK_REGION`
  - Purpose: override region for Bedrock runtime if needed.
  - Example: `us-east-1`
  - Note: for DynamoDB and most Lambda SDK calls, region is typically inherited from Lambda runtime and does not need explicit env configuration.

- `PLANNER_PROMPT_VERSION`
  - Purpose: track planner prompt/template version in logs and metadata.
  - Example: `v1`

## API Layer (if needed by frontend config)

### Frontend

- `VITE_API_BASE_URL`
  - Purpose: base URL for REST requests (including `POST /scenario`).
  - Example: `https://abc123.execute-api.us-east-1.amazonaws.com/prod`

## Local Development Notes

- Keep local env in a non-committed file (for example `.env.local`).
- Do not hardcode table names in Lambda code; always read from env.
- Fail fast at Lambda startup if required env vars are missing.

## V1 Readiness Checklist

- `SIMULATION_METADATA_TABLE` is set in Lambda configuration.
- Frontend has `VITE_API_BASE_URL` configured for your deployed API.
- `POST /scenario` succeeds and writes one row to DynamoDB.
- If using Bedrock in this slice: `BEDROCK_MODEL_ID` is set and invocation permissions are present.

## Expansion (Later Slices)

When adding services, extend this file by section:

1. Bedrock model/config vars
2. SQS queue URLs
3. WebSocket management endpoint vars
4. S3 bucket/key-prefix vars
5. All DynamoDB table names
6. External API keys/base URLs (if required)
