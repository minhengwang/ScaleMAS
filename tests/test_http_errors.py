import io
import json
import unittest
from urllib.error import HTTPError

import helpers  # noqa: F401  (puts the repository root on sys.path)
from scalemas.runtime import Responses


class ErrorTests(unittest.TestCase):
    def test_api_diagnostics_redact_credentials(self):
        client = Responses('https://api.openai.com/v1', 'secret-test-value', 10, 1)
        try:
            data = {'error': {'code': 'invalid_request', 'param': 'input',
                             'message': 'bad secret-test-value sk-anothersecret',
                             'untrusted_extra': 'do not emit'}}
            error = HTTPError('url', 400, 'bad', {}, io.BytesIO(json.dumps(data).encode()))
            result = client.error_details(error)
            self.assertIn('invalid_request', result)
            for excluded in ('secret-test-value', 'sk-anothersecret', 'do not emit'):
                self.assertNotIn(excluded, result)
        finally:
            client.close()

    def test_non_json_error_is_not_logged(self):
        client = Responses('https://api.openai.com/v1', 'key', 10, 1)
        try:
            error = HTTPError('url', 400, 'bad', {}, io.BytesIO(b'<html>sensitive</html>'))
            self.assertEqual(client.error_details(error), 'error details unavailable')
        finally:
            client.close()
