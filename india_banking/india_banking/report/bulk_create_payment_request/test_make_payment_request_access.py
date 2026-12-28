import unittest

import frappe

from india_banking.india_banking.report.bulk_create_payment_request.bulk_create_payment_request import (
	make_payment_request,
)


class TestMakePaymentRequestAccess(unittest.TestCase):
	def test_not_callable_from_the_web(self):
		self.assertNotIn(make_payment_request, frappe.whitelisted)
		self.assertNotIn(make_payment_request, frappe.guest_methods)
