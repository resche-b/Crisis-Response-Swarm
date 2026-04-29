import json
import os
import uuid
from datetime import datetime, timezone
from typing import Literal

import boto3
from pydantic import BaseModel, Field
from langchain_anthropic import ChatAnthropic
from prompts import SYSTEM_PROMPT
from langchain_core.messages import SystemMessage, HumanMessage

SIMULATION_METADATA_TABLE = os.environ["SIMULATION_METADATA_TABLE"]
ANTHROPIC_API_KEY_SECRET_ARN = os.environ["ANTHROPIC_API_KEY_SECRET_ARN"]
ANTHROPIC_MODEL = os.environ["ANTHROPIC_MODEL"]
CITY_DATA_FETCH_QUEUE_URL = os.environ["CITY_DATA_FETCH_QUEUE_URL"]

dynamodb = boto3.resource("dynamodb")
secrets_manager = boto3.client("secretsmanager")
sqs = boto3.client("sqs")
simulation_metadata_table = dynamodb.Table(SIMULATION_METADATA_TABLE)

def _response(status_code: int, body: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(body),
    }

def _get_anthropic_api_key() -> str:
    secret_response = secrets_manager.get_secret_value(
        SecretId=ANTHROPIC_API_KEY_SECRET_ARN
    )
    secret_string = secret_response["SecretString"]
    secret_json = json.loads(secret_string)
    api_key = secret_json["ANTHROPIC_API_KEY"]
    return api_key

class PlannerReasoning(BaseModel):
    city: str = Field(
        description="Why this city was selected. State whether explicit or inferred from context clues."
    )
    scenario_type: str = Field(
        description="Why this scenario type was selected based on input wording."
    )
    severity: str = Field(
        description="Why this severity level was selected from explicit indicators or inferred risk language."
    )
    time_pressure: str = Field(
        description="Why this time pressure value was selected, including explicit timing references or scenario defaults."
    )


class PlannerOutput(BaseModel):
    city: str = Field(
        description="City where the crisis is occurring."
    )
    state: str = Field(
        description="State where the selected city is located."
    )
    country: Literal["USA"] = Field(
        description="Country for this project phase. Must be USA."
    )
    scenario: str = Field(
        description="Clean, structured crisis description rewritten from raw user input."
    )
    scenario_type: Literal[
        "hurricane",
        "earthquake",
        "wildfire",
        "cyberattack",
        "pandemic",
        "flood",
        "other",
    ] = Field(
        description="Canonical scenario category used by simulation logic and downstream routing."
    )
    severity: Literal["low", "moderate", "severe", "catastrophic"] = Field(
        description="Inferred crisis severity level."
    )
    time_pressure_hours: int = Field(
        ge=0,
        le=168,
        description="Hours until peak crisis impact. Use 0 if crisis is already active."
    )
    reasoning: PlannerReasoning = Field(
        description="Field-by-field justification for city, scenario type, severity, and time pressure."
    )

def _extract_input(event: dict) -> str:
    body = json.loads(event["body"])
    user_input = body["input"].strip()
    if user_input == "":
        raise ValueError("Field 'input' must be non-empty.")
    return user_input

def _call_planner_llm(user_input: str) -> PlannerOutput:
    api_key = _get_anthropic_api_key()

    llm = ChatAnthropic(
        model=ANTHROPIC_MODEL,
        api_key=api_key,
        temperature=0,
    )

    structured_llm = llm.with_structured_output(PlannerOutput)

    planner_output = structured_llm.invoke([
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=f"Input: {user_input}"),
    ])

    return planner_output

def _persist_metadata(user_input: str, planner_output: PlannerOutput) -> dict:
    simulation_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()

    simulation_metadata_table.put_item(
        Item={
            "simulation_id": simulation_id,
            "raw_input": user_input,
            "scenario": planner_output.scenario,
            "scenario_type": planner_output.scenario_type,
            "city": planner_output.city,
            "state": planner_output.state,
            "country": planner_output.country,
            "severity": planner_output.severity,
            "time_pressure_hours": planner_output.time_pressure_hours,
            "status": "planned",
            "created_at": created_at,
            "simulation_plan_reasoning": planner_output.reasoning.model_dump(),
        }
    )

    sqs.send_message(
        QueueUrl=CITY_DATA_FETCH_QUEUE_URL,
        MessageBody=json.dumps(
            {
                "simulation_id": simulation_id,
                "city": planner_output.city,
                "state": planner_output.state,
                "country": planner_output.country,
                "scenario": planner_output.scenario,
                "scenario_type": planner_output.scenario_type,
                "severity": planner_output.severity,
                "time_pressure_hours": planner_output.time_pressure_hours,
                "created_at": created_at,
            }
        ),
    )

    return {
        "simulation_id": simulation_id,
        **planner_output.model_dump(),
        "created_at": created_at,
        "status": "planned",
    }


def lambda_handler(event, context):
    try:
        user_input = _extract_input(event)
        planner_output = _call_planner_llm(user_input)
        api_response = _persist_metadata(user_input, planner_output)
        return _response(200, api_response)

    except KeyError as key_error:
        return _response(400, {"error": f"Missing required field: {str(key_error)}"})

    except ValueError as value_error:
        return _response(400, {"error": str(value_error)})

    except Exception as exception:
        print("Simulation planner failed:", str(exception))
        return _response(500, {"error": "Internal server error"})