from typing import Any, Optional
from botocore.exceptions import ClientError
import requests
import boto3
import json
import logging
import os
from urllib3.util import Retry
from pprint import pprint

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
        "show-tags": "keyword,contributor",
    }
    response = session.get(url=GUARDIANAPIS_URL, params=params, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    pprint(response.json())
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


WANTED_KEYS = ("webPublicationDate", "webTitle", "webUrl")


def process_response_json(response_json: dict[str, Any]) -> list[dict[str, Any]]:
    """Select the wanted keys from each result in a Guardian search response.

    Returns an empty list only when the search matched no articles.
    Raises ValueError if the API returned an error or the JSON is missing
    the expected keys.
    """
    response = response_json.get("response")
    if response is None:
        raise ValueError("No 'response' in returned JSON")
    if response.get("status") != "ok":
        message = response.get("message", "no message provided")
        raise ValueError(f"Guardian API returned an error: {message}")
    if "results" not in response:
        raise ValueError("No 'results' in returned JSON")
    return [{key: result[key] for key in WANTED_KEYS} for result in response["results"]]


def send_to_sqs(messages: list[dict], queue_name: str) -> list[str]:
    """Send one SQS message per article, as JSON.

    Args:
        messages (list[dict]): The articles to send, one dict per article.
        queue_name (str): The name of the queue that will receive the messages.

    Returns:
        list[str]: The SQS message IDs, in sending order.

    Raises:
        botocore.exceptions.ClientError: For unknown queues or missing permissions.
    """
    sqs = boto3.client("sqs", region_name="eu-west-2")
    queue_url = sqs.get_queue_url(QueueName=queue_name)["QueueUrl"]
    message_ids = []
    for message in messages:
        body = json.dumps(message)
        response = sqs.send_message(QueueUrl=queue_url, MessageBody=body)
        message_ids.append(response["MessageId"])
    return message_ids


def lambda_handler(event: dict, context):
    """Fetch articles for the query and send them to SQS.

    Args:
        event (dict): Expected keys: content, sqs_name, and optionally date (YYYY-MM-DD).
        context: The Lambda context object (unused).

    Raises:
        ValueError: For missing event keys.
    """

    def required_contents(key: str) -> str:
        if value := event.get(key):
            return value
        else:
            raise ValueError(f"A required key is missing from event: {key}")

    content = required_contents("content")
    sqs_name = required_contents("sqs_name")
    date = event.get("date")

    logger.info(json.dumps({"event": "run_start", "query": content, "from_date": date}))

    api_key = get_api_key()
    session = make_session()
    articles = fetch_all(session, api_key, content, from_date=date)
    sent = 0
    if articles:
        sent = len(send_to_sqs(articles, sqs_name))
    else:
        logger.info(json.dumps({"event": "nothing_to_send"}))
    logger.info(
        json.dumps({"event": "run_end", "fetched": len(articles), "sent": sent})
    )
