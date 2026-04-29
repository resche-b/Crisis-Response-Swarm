# Crisis Response Swarm - Architecture (Slice 1 Minimal, Agentic-First)

This document defines only the first vertical slice. Keep it minimal and runnable before adding more services.
This slice is agentic-first: Bedrock performs reasoning, while deterministic code validates and persists.

## Purpose

Accept one natural-language scenario input, run the Simulation Planner AI agent, store metadata, and return a response to the frontend loading screen.

## Initial Request Flow

1. Frontend sends `POST /scenario` with:
   - `input` (string)
2. API Gateway routes request to `SimulationPlannerLambda`.
3. `SimulationPlannerLambda`:
   - Uses Bedrock via LangChain to produce structured planner output.
   - Orchestrates planner steps with a minimal LangGraph flow:
     - `extract_input` -> `planner_agent_call` -> `validate_output` -> `persist_metadata`
   - Applies deterministic validation (required fields, type checks, bounds checks).
   - Writes simulation metadata to DynamoDB table `SimulationMetadata`.
4. Lambda returns structured scenario response to the frontend.
5. Frontend uses response to render loading state.

## In Scope (This Slice)

- One REST route: `POST /scenario`
- One Lambda: `SimulationPlannerLambda`
- One DynamoDB table: `SimulationMetadata`
- One Bedrock model invocation through LangChain in planner path

## Out Of Scope (Later Slices)

- Round orchestration and agent execution
- Queues and multi-lambda simulation loop
- Real city data fetch pipeline
- WebSocket streaming of full simulation events
- Replay, fork, and report features

## Architecture Rule For All Future Slices

- AI agents (Bedrock) handle planning, interpretation, and free-form behavior.
- LangGraph manages multi-step workflow state and retries.
- LangChain handles prompt templates, output schemas, and parsing/guardrails.
- Deterministic code is limited to validation, invariants, and world-state application.
- Large external payloads are preprocessed into deterministic structured artifacts first; LLMs consume summaries and targeted retrieval slices, never raw multi-hundred-thousand-line API responses.
