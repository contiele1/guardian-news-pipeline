from src.main import (
    get_api_key,
    call_api,
    process_response_json,
    send_to_queue,
    lambda_handler,
)
import pytest
from unittest.mock import patch, MagicMock
import json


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


def get_test_data():
    with open("tests/resources/query_result.json", "r") as f:
        return json.load(f)


response_json = get_test_data()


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


class TestCallApi:
    @patch("requests.get")
    def test_function_returns_None_if_error(self, mock_get):
        mock_get.return_value.status_code = 201
        mock_get.return_value.json.return_value = response_json
        selected_results = call_api(api_key="test", content="foo")
        assert selected_results == None

    @patch("requests.get")
    @patch("src.main.process_response_json")
    def test_function_call_process_funct_and_returns_selected_results(
        self, mock_process, mock_get
    ):
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = response_json
        mock_process.return_value = process_response_json(response_json)
        selected_results = call_api(api_key="test", content="foo")

        mock_process.assert_called_once_with(response_json)
        assert selected_results == process_response_json(response_json)


class TestSendToQueue:
    @patch("boto3.client")
    def test_function_calls_sqs_client_for_every_message(self, mock_boto_client):
        mock_sqs = MagicMock()
        mock_boto_client.return_value = mock_sqs
        mock_sqs.send_message.return_value = {"MessageId": "id"}
        message_Ids = send_to_queue(["message1", "message2"], "guardian_content")
        assert message_Ids == ["id", "id"]
        message_Ids = send_to_queue(
            ["message1", "message2", "message3"], "guardian_content"
        )
        assert message_Ids == ["id", "id", "id"]


class TestLambdaHandler:
    def test_function_raises_value_error_if_key_missing(self):
        event = {"content": "Harry Potter"}
        with pytest.raises(ValueError):
            lambda_handler(event, {})
        event = {"api_key": "foo"}
        with pytest.raises(ValueError):
            lambda_handler(event, {})

    @patch("src.main.get_api_key", return_value="foo")
    @patch("src.main.call_api")
    @patch("src.main.send_to_queue")
    def test_function_calls_call_api_and_send_to_queue(
        self, mock_send, mock_call, mock_get_key
    ):
        event = {"content": "Harry Potter", "sqs_name": "guardian_content"}
        mock_call.return_value = "Article on Harry Potter"
        lambda_handler(event, {})
        mock_get_key.assert_called_once_with()
        mock_call.assert_called_once_with("foo", "Harry Potter", None)
        mock_send.assert_called_once_with("Article on Harry Potter", "guardian_content")
