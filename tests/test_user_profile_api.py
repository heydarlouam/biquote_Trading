from datetime import datetime, timezone
from decimal import Decimal as D
import tempfile
import unittest

try:
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None

from biquote_trading.api import create_app
from biquote_trading.catalogue import InstrumentCatalogue, InstrumentMetadata
from biquote_trading.domain import Instrument, Quote
from biquote_trading.market_data import QuoteStore
from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.registry import AccountRegistry

ADMIN_KEY = 'user-profile-test-admin-key-24-chars'
PEPPER = 'user-profile-test-key-pepper-at-least-32-chars'

@unittest.skipIf(TestClient is None, 'Install the optional API dependencies')
class UserProfileApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SQLiteStateStore(f'{self.temp.name}/profile.sqlite3')
        self.registry = AccountRegistry(self.store, pepper=PEPPER, default_balance='0')
        instrument = Instrument('XAUUSD', D('100'), 'USD', D('0.01'), D('0.01'), D('1000'), 2)
        catalogue = InstrumentCatalogue([InstrumentMetadata(instrument, 'broker', True, 300)])
        self.quotes = QuoteStore()
        self.quotes.update(Quote('XAUUSD', D('2000'), D('2001'), datetime.now(timezone.utc)))
        self.client = TestClient(create_app(None, self.quotes, catalogue, registry=self.registry, admin_key=ADMIN_KEY))
        response = self.client.post('/auth/register', json={'fullName':'Profile Customer','email':'profile-customer@example.com','password':'valid-password-123'})
        self.assertEqual(response.status_code, 201, response.text)
        self.session = response.json()
        self.headers = {'Authorization': f"Bearer {self.session['accessToken']}"}

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_user_profile_contains_account_financials_and_can_update_name(self):
        profile = self.client.get('/profile', headers=self.headers)
        self.assertEqual(profile.status_code, 200, profile.text)
        body = profile.json()
        self.assertEqual(body['id'], self.session['user']['id'])
        self.assertEqual(body['full_name'], 'Profile Customer')
        self.assertEqual(body['role'], 'user')
        self.assertEqual(D(body['balance']), D('0'))
        self.assertIn('liquidated', body)
        self.assertIn('equity', body)
        self.assertIn('used_margin', body)
        self.assertIn('free_margin', body)

        updated = self.client.patch('/profile', headers=self.headers, json={'full_name':'Updated Customer'})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()['full_name'], 'Updated Customer')
        identity = self.client.get('/auth/me', headers=self.headers)
        self.assertEqual(identity.json()['user']['fullName'], 'Updated Customer')

    def test_rate_limit_is_persistent_and_blocks_after_configured_attempts(self):
        url = '/auth/rate-limit'
        payload = {'p_identifier':'user@example.com','p_type':'email','p_max_attempts':3,'p_window_minutes':15}
        self.assertEqual(self.client.post(url, json=payload).json(), {'allowed':True})
        self.assertEqual(self.client.post(url, json=payload).json(), {'allowed':True})
        self.assertEqual(self.client.post(url, json=payload).json(), {'allowed':True})
        self.assertEqual(self.client.post(url, json=payload).json(), {'allowed':False})
        payload['p_identifier'] = 'another@example.com'
        self.assertEqual(self.client.post(url, json=payload).json(), {'allowed':True})

    def test_invalid_rate_limit_parameters_are_rejected(self):
        response = self.client.post('/auth/rate-limit', json={'p_identifier':'x','p_type':'email','p_max_attempts':0,'p_window_minutes':15})
        self.assertEqual(response.status_code, 422, response.text)

if __name__ == '__main__':
    unittest.main()