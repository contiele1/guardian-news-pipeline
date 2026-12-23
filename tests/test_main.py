from src.main import (
    get_api_key,
    make_session,
    fetch_page,
    process_response_json,
    fetch_all,
    send_to_sqs,
    lambda_handler,
)
import pytest
from unittest.mock import patch, MagicMock
import json
import requests


class TestGetApiKey:

    def test_function_returns_api_key_if_present_in_env(self, monkeypatch):
        monkeypatch.setenv("GUARDIAN_API_KEY", "this_is_the_key")
        with patch("boto3.client") as mock_boto_client:
            assert get_api_key() == "this_is_the_key"
        mock_boto_client.assert_not_called()

    def test_function_returns_param_if_key_not_present_in_env(self, monkeypatch):
        monkeypatch.delenv("GUARDIAN_API_KEY", raising=False)
        monkeypatch.setenv("API_KEY_PARAMETER", "secret_name")
        with patch("boto3.client") as mock_boto_client:
            mock_ssm = mock_boto_client.return_value
            mock_ssm.get_parameter.return_value = {"Parameter": {"Value": "ssm_key"}}
            assert get_api_key() == "ssm_key"
        mock_boto_client.assert_called_once_with("ssm", region_name="eu-west-2")
        mock_ssm.get_parameter.assert_called_once_with(
            Name="secret_name", WithDecryption=True
        )

    def test_function_raises_value_error_if_key_or_param_absent(self, monkeypatch):
        monkeypatch.delenv("GUARDIAN_API_KEY", raising=False)
        monkeypatch.delenv("API_KEY_PARAMETER", raising=False)
        with pytest.raises(ValueError, match="No API key"):
            get_api_key()


class TestMakeSession:

    def test_function_returns_request_session(self):
        session = make_session()
        adapter = session.get_adapter("https://content.guardianapis.com")
        assert adapter.max_retries.total == 5
        assert adapter.max_retries.status_forcelist == [429, 500, 502, 503, 504]
        assert adapter.max_retries.allowed_methods == ["GET"]


def get_test_data():
    with open("tests/resources/query_result.json", "r") as f:
        return json.load(f)


response_json = get_test_data()


class TestFetchPage:

    def test_function_returns_json(self):
        session = MagicMock()
        session.get.return_value.json.return_value = response_json
        page_json = fetch_page(session=session, api_key="test", query="Harry Potter")
        assert page_json == response_json

    def test_function_called_with_args(self):
        session = MagicMock()
        fetch_page(session=session, api_key="test", query="Harry Potter")
        kwargs = session.get.call_args.kwargs
        assert kwargs["url"] == "https://content.guardianapis.com/search"
        assert kwargs["params"]["api-key"] == "test"
        assert kwargs["params"]["q"] == "Harry Potter"
        assert kwargs["params"]["show-tags"] == "keyword,contributor"
        assert kwargs["timeout"] == (5, 30)

    def test_function_raises_error(self):
        session = MagicMock()
        session.get.return_value.raise_for_status.side_effect = requests.HTTPError(
            "503"
        )
        with pytest.raises(requests.HTTPError, match="503"):
            fetch_page(session=session, api_key="test", query="Harry Potter")
        session.get.return_value.json.assert_not_called()


class TestProcessResponseJSON:

    def test_function_returns_list_of_dicts(self):
        processed_response = process_response_json(response_json)
        assert type(processed_response) == list
        assert all(type(content) == dict for content in processed_response)

    def test_function_returns_list_of_dicts_with_right_format(self):
        processed_response = process_response_json(response_json)
        assert all(len(content) == 3 for content in processed_response)
        assert all(content.get("webPublicationDate") for content in processed_response)
        assert all(content.get("webTitle") for content in processed_response)
        assert all(content.get("webUrl") for content in processed_response)

    def test_function_raises_errors(self):
        with pytest.raises(ValueError, match="No 'response' in returned JSON"):
            process_response_json({"hello": "hi"})
        with pytest.raises(
            ValueError,
            match="Guardian API returned an error: something went horribly wrong",
        ):
            process_response_json(
                {
                    "response": {
                        "status": "not_ok",
                        "message": "something went horribly wrong",
                    }
                }
            )
        with pytest.raises(ValueError, match="no message provided"):
            process_response_json({"response": {"status": "not_ok"}})
        with pytest.raises(ValueError, match="No 'results' in returned JSON"):
            process_response_json({"response": {"status": "ok"}})


class TestFetchAll:

    @patch("src.main.fetch_page")
    def test_function_returns_articles(self, mock_fetch_page):
        mock_fetch_page.return_value = response_json
        session = MagicMock()
        assert fetch_all(session, "test", "Harry Potter") == process_response_json(
            response_json
        )
        mock_fetch_page.assert_called_once_with(
            session, "test", "Harry Potter", page=1, from_date=None
        )
        fetch_all(session, "test", "Harry Potter", from_date="2026-01-01")
        mock_fetch_page.assert_called_with(
            session, "test", "Harry Potter", page=1, from_date="2026-01-01"
        )


class TestSendToSqs:

    @patch("boto3.client")
    def test_function_calls_sqs_client_for_every_message(self, mock_boto_client):
        mock_sqs = MagicMock()
        mock_boto_client.return_value = mock_sqs
        mock_sqs.send_message.return_value = {"MessageId": "id"}
        message_Ids = send_to_sqs(["message1", "message2"], "guardian_content")
        assert message_Ids == ["id", "id"]
        message_Ids = send_to_sqs(
            ["message1", "message2", "message3"], "guardian_content"
        )
        assert message_Ids == ["id", "id", "id"]


class TestLambdaHandler:

    def test_function_raises_value_error_if_key_missing(self):
        event = {"content": "Harry Potter"}
        with pytest.raises(
            ValueError, match="A required key is missing from event: sqs_name"
        ):
            lambda_handler(event, {})
        event = {"content": "Harry Potter", "sqs_name": ""}
        with pytest.raises(
            ValueError, match="A required key is missing from event: sqs_name"
        ):
            lambda_handler(event, {})
        event = {"sqs_name": "guardian_content"}
        with pytest.raises(
            ValueError, match="A required key is missing from event: content"
        ):
            lambda_handler(event, {})
        event = {"content": "", "sqs_name": "guardian_content"}
        with pytest.raises(
            ValueError, match="A required key is missing from event: content"
        ):
            lambda_handler(event, {})

    @patch("src.main.get_api_key")
    @patch("src.main.make_session")
    @patch("src.main.fetch_all")
    @patch("src.main.send_to_sqs")
    def test_function_calls_get_api_key_fetch_all_and_send_to_sqs(
        self, mock_send, mock_fetch_all, mock_make_session, mock_get_key
    ):
        event = {"content": "Harry Potter", "sqs_name": "guardian_content"}
        mock_get_key.return_value = "foo"
        session = MagicMock()
        mock_make_session.return_value = session
        articles = [{"webTitle": "Article on Harry Potter"}]
        mock_fetch_all.return_value = articles
        lambda_handler(event, {})
        mock_get_key.assert_called_once_with()
        mock_fetch_all.assert_called_once_with(
            session, "foo", "Harry Potter", from_date=None
        )
        mock_send.assert_called_once_with(articles, "guardian_content")

    @patch("src.main.get_api_key")
    @patch("src.main.make_session")
    @patch("src.main.fetch_all")
    @patch("src.main.send_to_sqs")
    def test_send_function_not_called_if_no_articles_fetched(
        self, mock_send, mock_fetch_all, mock_make_session, mock_get_key
    ):
        event = {"content": "Harry Potter", "sqs_name": "guardian_content"}
        mock_get_key.return_value = "foo"
        session = MagicMock()
        mock_make_session.return_value = session
        articles = []
        mock_fetch_all.return_value = articles
        lambda_handler(event, {})
        mock_get_key.assert_called_once_with()
        mock_fetch_all.assert_called_once_with(
            session, "foo", "Harry Potter", from_date=None
        )
        mock_send.assert_not_called()
