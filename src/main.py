from typing import Any, Optional
from botocore.exceptions import ClientError
import requests
import boto3
import json
import os

GUARDIANAPIS_URL = "https://content.guardianapis.com/search"


def get_api_key() -> str:
    """Return the Guardian API key.

    Locally, the key is read from the GUARDIAN_API_KEY environment variable,
    which local.py loads from .env. In Lambda, that variable is not set, so
    the key is read from the SSM SecureString parameter whose name is in
    API_KEY_PARAMETER (set by Terraform).

    Returns:
        str: The Guardian API key.

    Raises:
        ValueError: If neither GUARDIAN_API_KEY nor API_KEY_PARAMETER is set.
        botocore.exceptions.ClientError: If the SSM call fails, for example
            because the parameter doesn't exist or the role can't read it.
    """
    if api_key := os.getenv("GUARDIAN_API_KEY"):
        return api_key
    elif parameter_name := os.getenv("API_KEY_PARAMETER"):
        ssm = boto3.client("ssm", region_name="eu-west-2")
        response = ssm.get_parameter(Name=parameter_name, WithDecryption=True)
        return response["Parameter"]["Value"]
    else:
        raise ValueError(
            "No API key: set GUARDIAN_API_KEY (local) or API_KEY_PARAMETER (Lambda)"
        )


def call_api(
    api_key: str, content: str, date: str = None, debug: bool = True
) -> Optional[list[dict[str, Any]]]:
    """Make a call to the Guardian search API.

    Args:
        api_key (str): API key for guardianpapis.com
        content (str): Keyword to search
        date (str): Date to start search from
        debug (bool, optional): Print debug info. Defaults to True.

    Returns:
        Optional[list[dict[str, Any]]]: A list of relevant searches, or None
        if something went wrong.
    """
    params = {"q": content, "from-date": date, "order-by": "newest", "api-key": api_key}
    response = requests.get(url=GUARDIANAPIS_URL, params=params)

    if response.status_code != 200:
        print(f"Failed to get response: {response.status_code=}")
        return None

    if debug:
        print(f"Response from the Guardian API: ${response}")

    selected_results = process_response_json(response.json())

    if not selected_results:
        print(f"No results found for keyword {content}")
        return None

    return selected_results


def process_response_json(response_json: dict[str, Any]) -> list[dict[str, Any]]:
    if "response" not in response_json:
        print("No 'response' in returned JSON")
        return []
    if "results" not in response_json["response"]:
        print("No 'results' in returned JSON")
        return []
    results = response_json["response"]["results"]
    return [
        {
            "webPublicationDate": result["webPublicationDate"],
            "webTitle": result["webTitle"],
            "webUrl": result["webUrl"],
        }
        for result in results
    ]


def send_to_queue(messages: list, sqs_name: str):
    sqs = boto3.client("sqs", region_name="eu-west-2")
    try:
        queue_url = sqs.get_queue_url(QueueName=sqs_name)["QueueUrl"]
        message_Ids = []
        for message in messages:
            message = json.dumps(message)
            response = sqs.send_message(QueueUrl=queue_url, MessageBody=message)
            print(response["MessageId"])
            message_Ids.append(response["MessageId"])
        return message_Ids
    except ClientError as e:
        print(f"AWS ClientError: {e.response['Error']['Message']}")
    except Exception as e:
        print(f"Unexpected error: {e}")


def lambda_handler(event, context):
    def required_contents(key: str) -> str:
        if value := event.get(key):
            return value
        else:
            raise ValueError(f"A required key is missing from event: {key}")

    content = required_contents("content")
    sqs_name = required_contents("sqs_name")
    date = event.get("date")
    api_key = get_api_key()

    if messages := call_api(api_key, content, date):
        send_to_queue(messages, sqs_name)
    else:
        print("No messages to send to queue")
