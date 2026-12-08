from typing import Any, Optional
from botocore.exceptions import ClientError
import requests
import boto3
import json
import logging
import os
from urllib3.util import Retry

GUARDIANAPIS_URL = "https://content.guardianapis.com/search"
REQUEST_TIMEOUT = (5, 30)
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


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


def make_session() -> requests.Session:
    """Return a requests session that retries failed GET requests.

    Requests that get a 429 or a 500, 502, 503 or 504 response are retried
    up to 5 times with exponential backoff, waiting as long as a Retry-After
    header asks when there is one.

    Returns:
        requests.Session: A session with the retry policy mounted for HTTPS.
    """
    retry = Retry(
        total=5,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = requests.adapters.HTTPAdapter(max_retries=retry)
    session = requests.Session()
    session.mount("https://", adapter)
    return session


def fetch_page(
    session: requests.Session,
    api_key: str,
    query: str,
    page: int = 1,
    from_date: str | None = None,
) -> dict:
    """Fetch one page of the Guardian search results.

    Args:
        session (requests.Session): A session with retries, e.g. from make_session().
        api_key (str): The key to call the Guardian API.
        query (str): The keyword(s) to search.
        page (int, optional): The page number to fetch, starting at 1. Defaults to 1.
        from_date (str, optional): Earliest publication date, as YYYY-MM-DD. Defaults to None (no lower limit).

    Returns:
       dict: The parsed JSON response, including paging fields.

    Raises:
       requests.HTTPError: If the response status is an error after retries.
    """
    params = {
        "q": query,
        "from-date": from_date,
        "order-by": "newest",
        "page": page,
        "api-key": api_key,
    }
    response = session.get(url=GUARDIANAPIS_URL, params=params, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    return response.json()


def fetch_all(
    session: requests.Session, api_key: str, query: str, from_date: str | None = None
) -> list[dict]:
    """Fetch all matching articles. (Currently fetches only the first page; pagination is added next.)

    Args:
        session (requests.Session): A session with retries, e.g. from make_session().
        api_key (str): The key to call the Guardian API.
        query (str): The keyword(s) to search.
        from_date (str, optional): Earliest publication date, as YYYY-MM-DD. Defaults to None (no lower limit).

    Returns:
        list[dict]: The selected fields of each article.
    """

    page_json = fetch_page(session, api_key, query, page=1, from_date=from_date)
    articles = process_response_json(page_json)
    logger.info(
        json.dumps({"event": "page_fetched", "page": 1, "articles": len(articles)})
    )
    return articles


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


def send_to_sqs(messages: list[dict], queue_name: str) -> list[str]:
    sqs = boto3.client("sqs", region_name="eu-west-2")
    queue_url = sqs.get_queue_url(QueueName=queue_name)["QueueUrl"]
    message_ids = []
    for message in messages:
        body = json.dumps(message)
        response = sqs.send_message(QueueUrl=queue_url, MessageBody=body)
        message_ids.append(response["MessageId"])
    return message_ids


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
        send_to_sqs(messages, sqs_name)
    else:
        print("No messages to send to queue")
