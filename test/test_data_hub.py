import pytest
import requests

from src import data_hub
from src.data_hub import DataHub
from src.errors import UploaderError
from src.settings import Settings


class Response:
    def __init__(self, body, status_code=200):
        self.body, self.status_code = body, status_code

    def json(self):
        if self.body is None:
            raise ValueError('not JSON')
        return self.body


@pytest.fixture
def api(monkeypatch):
    """A DataHub whose requests are answered with api.answer and kept in api.sent."""
    hub = DataHub(Settings(api_url='https://hub.test', token='TOKEN', submission='S1'))
    hub.sent = []

    def post(url, headers, json, timeout):
        hub.sent.append((url, headers, json['query']))
        if isinstance(hub.answer, Exception):
            raise hub.answer
        return hub.answer
    monkeypatch.setattr(requests, 'post', post)
    return hub


BATCH = {'_id': 'B', 'bucketName': 'b', 'filePrefix': 'p', 'files': []}


def test_sends_the_token_and_submission(api):
    api.answer = Response({'data': {'createTempCredentials': {'accessKeyId': 'a'}}})
    assert api.credentials() == {'accessKeyId': 'a'}
    url, headers, query = api.sent[0]
    assert url == 'https://hub.test' and headers == {'Authorization': 'Bearer TOKEN'}
    assert 'submissionID: "S1"' in query


def test_version_check_does_not_send_the_token(api):
    api.answer = Response({'data': {'retrieveCLIUploaderVersion': '4.3'}})
    assert api.expected_version() == '4.3'
    assert api.sent[0][1] == {}


def test_create_batch(api):
    api.answer = Response({'data': {'createBatch': BATCH}})
    assert api.create_batch('data file', ['a "b".txt']) == BATCH
    assert 'type: "data file"' in api.sent[0][2]
    assert r'files: ["a \"b\".txt"]' in api.sent[0][2]


def test_create_batch_needs_a_complete_answer(api):
    api.answer = Response({'data': {'createBatch': {**BATCH, 'bucketName': None}}})
    with pytest.raises(UploaderError, match='incomplete'):
        api.create_batch('metadata', ['a'])


def test_update_batch(api):
    api.answer = Response({'data': {'updateBatch': {'_id': 'B'}}})
    api.update_batch('B', [('a', True, [], False), ('b', False, ['it "broke"'], False)])
    query = api.sent[0][2]
    assert '{fileName: "a", succeeded: true, errors: [], skipped: false}' in query
    assert r'errors: ["it \"broke\""]' in query and 'uploading: false' in query


def test_heartbeat_message(api):
    api.answer = Response({'data': {'updateBatch': {'_id': 'B'}}})
    api.update_batch('B', uploading=True)
    assert 'files: [], uploading: true' in api.sent[0][2]


@pytest.mark.parametrize('method, limit, args', [
    ('create_batch', 'MAX_CREATE_BATCH_SIZE', ('metadata', ['a'])),
    ('update_batch', 'MAX_UPDATE_BATCH_SIZE', ('B',)),
])
def test_requests_that_are_too_large_are_not_sent(api, monkeypatch, method, limit, args):
    monkeypatch.setattr(data_hub, limit, 10)
    with pytest.raises(UploaderError, match='too many'):
        getattr(api, method)(*args)
    assert api.sent == []


@pytest.mark.parametrize('answer, expected', [
    (Response({'errors': [{'message': 'no access'}, {'message': 'go away'}]}), 'no access; go away'),
    (Response({'errors': [{'message': 'bad query'}]}, 400), 'bad query'),
    (Response(None, 502), 'HTTP status 502'),
    (Response(None, 200), 'HTTP status 200'),
    (Response({'data': None}), 'empty answer'),
    (Response({'data': {'retrieveFileNodeConfig': None}}), 'empty answer'),
    (requests.ConnectionError('offline'), 'no answer from Data Hub'),
])
def test_errors_are_explained(api, answer, expected):
    api.answer = answer
    with pytest.raises(UploaderError, match=expected):
        api.file_config()
