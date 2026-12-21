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

ADMIN_KEY = 'admin-ticket-test-key-with-at-least-24-chars'
PEPPER = 'ticket-account-key-pepper-with-at-least-32-chars'

@unittest.skipIf(TestClient is None, 'Install the optional API dependencies')
class TicketApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SQLiteStateStore(f'{self.temp.name}/tickets.sqlite3')
        self.registry = AccountRegistry(self.store, pepper=PEPPER, default_balance='10000')
        instrument = Instrument('XAUUSD', D('100'), 'USD', D('0.01'), D('0.01'), D('1000'), 2)
        catalogue = InstrumentCatalogue([InstrumentMetadata(instrument, 'broker', True, 300)])
        quotes = QuoteStore()
        quotes.update(Quote('XAUUSD', D('2000'), D('2001'), datetime.now(timezone.utc)))
        self.client = TestClient(create_app(None, quotes, catalogue, registry=self.registry, admin_key=ADMIN_KEY))
        admin = self.client.post('/auth/admin/register', json={'fullName':'Ticket Admin','email':'ticket-admin@example.com','password':'valid-password-123','adminKey':ADMIN_KEY})
        self.assertEqual(admin.status_code, 201, admin.text)
        self.admin = {'Authorization': f"Bearer {admin.json()['accessToken']}"}
        user = self.client.post('/auth/register', json={'fullName':'Ticket User','email':'ticket-user@example.com','password':'valid-password-123'})
        self.assertEqual(user.status_code, 201, user.text)
        self.user = {'Authorization': f"Bearer {user.json()['accessToken']}"}
        self.other = self.client.post('/auth/register', json={'fullName':'Other User','email':'other-ticket-user@example.com','password':'valid-password-123'})
        self.assertEqual(self.other.status_code, 201, self.other.text)
        self.other_headers = {'Authorization': f"Bearer {self.other.json()['accessToken']}"}

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_ticket_lifecycle_and_admin_read_receipt(self):
        created = self.client.post('/tickets', headers=self.user, json={'subject':'Deposit not received','category':'deposit','message':'I sent the deposit yesterday.'})
        self.assertEqual(created.status_code, 201, created.text)
        ticket = created.json()
        self.assertEqual(ticket['status'], 'open')
        self.assertEqual(ticket['category'], 'deposit')
        messages = self.client.get(f"/tickets/{ticket['id']}/messages", headers=self.user).json()['messages']
        self.assertEqual(len(messages), 1)
        self.assertIsNone(messages[0]['readAt'])

        inbox = self.client.get('/admin/tickets', headers=self.admin)
        self.assertEqual(inbox.status_code, 200, inbox.text)
        self.assertEqual(inbox.json()['tickets'][0]['id'], ticket['id'])
        viewed = self.client.get(f"/admin/tickets/{ticket['id']}/messages", headers=self.admin)
        self.assertEqual(viewed.status_code, 200, viewed.text)
        self.assertIsNotNone(viewed.json()['messages'][0]['readAt'])
        customer_view = self.client.get(f"/tickets/{ticket['id']}/messages", headers=self.user)
        self.assertIsNotNone(customer_view.json()['messages'][0]['readAt'])
        aggregated = self.client.get("/ticket-messages", headers=self.user)
        self.assertEqual(aggregated.status_code, 200, aggregated.text)
        self.assertEqual({m["ticketId"] for m in aggregated.json()["messages"]}, {ticket["id"]})
        forbidden_aggregate = self.client.get("/ticket-messages", headers=self.admin)
        self.assertEqual(forbidden_aggregate.status_code, 403)

        reply = self.client.post(f"/admin/tickets/{ticket['id']}/messages", headers=self.admin, json={'message':'We are checking this for you.'})
        self.assertEqual(reply.status_code, 201, reply.text)
        self.assertIsNone(reply.json()['readAt'])
        marked = self.client.post(f"/tickets/{ticket['id']}/messages/read", headers=self.user)
        self.assertEqual(marked.status_code, 200, marked.text)
        self.assertEqual(marked.json()['markedCount'], 1)
        customer_messages = self.client.get(f"/tickets/{ticket['id']}/messages", headers=self.user).json()['messages']
        support_reply = next(message for message in customer_messages if message['id'] == reply.json()['id'])
        self.assertIsNotNone(support_reply['readAt'])
        progress = self.client.patch(f"/admin/tickets/{ticket['id']}", headers=self.admin, json={'status':'in_progress'})
        self.assertEqual(progress.status_code, 200, progress.text)
        self.assertEqual(progress.json()['status'], 'in_progress')
        customer_reply = self.client.post(f"/tickets/{ticket['id']}/messages", headers=self.user, json={'message':'Thank you.'})
        self.assertEqual(customer_reply.status_code, 201, customer_reply.text)

        closed = self.client.patch(f"/admin/tickets/{ticket['id']}", headers=self.admin, json={'status':'closed'})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(closed.json()['status'], 'closed')
        self.assertIsNotNone(closed.json()['closedAt'])
        self.assertEqual(closed.json()['closedBy'], self.client.get('/auth/me', headers=self.admin).json()['user']['id'])
        self.assertEqual(self.client.post(f"/tickets/{ticket['id']}/messages", headers=self.user, json={'message':'Can I still reply?' }).status_code, 409)
        self.assertEqual(self.client.post(f"/admin/tickets/{ticket['id']}/messages", headers=self.admin, json={'message':'Closed reply'}).status_code, 409)

    def test_user_cannot_change_status_or_access_another_users_ticket(self):
        created = self.client.post('/tickets', headers=self.user, json={'subject':'Verification','category':'verification','message':'Please verify my account.'})
        ticket_id = created.json()['id']
        self.assertEqual(self.client.patch(f'/admin/tickets/{ticket_id}', headers=self.user, json={'status':'closed'}).status_code, 403)
        self.assertEqual(self.client.get(f'/tickets/{ticket_id}/messages', headers=self.other_headers).status_code, 404)
        self.assertEqual(self.client.post(f'/tickets/{ticket_id}/messages', headers=self.other_headers, json={'message':'Not my ticket'}).status_code, 404)

    def test_ticket_validation_rejects_empty_content(self):
        response = self.client.post('/tickets', headers=self.user, json={'subject':'  ','category':'general','message':'hello'})
        self.assertEqual(response.status_code, 422)

if __name__ == '__main__':
    unittest.main()