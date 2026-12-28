# Copyright (c) 2024, Aerele Technologies Private Limited and contributors
# For license information, please see license.txt

import json
from urllib.parse import urlsplit, urlunsplit

import frappe
import requests
from frappe.model.document import Document
from frappe.utils import cint, cstr
from frappe.utils.password import decrypt, encrypt
from requests.models import Response

from india_banking.utils import extract_error_message

ENCRYPTED_PREFIX = "enc:v1:"
LOG_FIELDS = ("header", "payload", "response")


class IndiaBankingRequestLog(Document):
	def before_save(self):
		self.url = scrub_log_url(self.url)
		if not (
			cint(self.encrypted)
			or cint(frappe.db.get_single_value("India Banking Settings", "encrypt_log"))
		):
			return

		try:
			values = {field: encrypt_log_data(self.get(field)) for field in LOG_FIELDS}
		except Exception:
			# Keep the original request and response text if encryption fails.
			self.encrypted = 0
		else:
			for field, value in values.items():
				self.set(field, value)
			self.encrypted = 1

	@frappe.whitelist()
	def decrypt_log(self):
		frappe.only_for("System Manager")
		self.check_permission("read")
		return {field: decrypt_log_data(self.get(field)) for field in LOG_FIELDS}

	@frappe.whitelist()
	def show_failure_message(self):
		frappe.only_for("System Manager")
		self.check_permission("read")
		extract_error_message(
			json.loads(decrypt_log_data(self.response)), show_message=True
		)

	@staticmethod
	def clear_old_logs(days=30):
		from frappe.query_builder import Interval
		from frappe.query_builder.functions import Now

		table = frappe.qb.DocType("India Banking Request Log")
		frappe.db.delete(
			table, filters=(table.creation < (Now() - Interval(days=days)))
		)


def encrypt_log_data(data):
	if not data:
		return data
	data = cstr(data)
	if data.startswith(ENCRYPTED_PREFIX):
		decrypt(data[len(ENCRYPTED_PREFIX) :])
		return data
	return ENCRYPTED_PREFIX + encrypt(data)


def decrypt_log_data(data):
	if data and data.startswith(ENCRYPTED_PREFIX):
		return decrypt(data[len(ENCRYPTED_PREFIX) :])
	return data


def scrub_log_url(url):
	if not url:
		return url
	try:
		parts = urlsplit(url)
		return urlunsplit((parts.scheme, parts.hostname or "", parts.path, "", ""))
	except ValueError:
		return "***REDACTED***"


def format_with_indent(data):
	try:
		if isinstance(data, dict):
			return json.dumps(data, indent=4)
		elif isinstance(data, requests.structures.CaseInsensitiveDict):
			return json.dumps(dict(data), indent=4)
		else:
			return format_with_indent(json.loads(data))

	except Exception:
		frappe.log_error(
			title="Error in formatting data", message=frappe.get_traceback()
		)
		return data


@frappe.whitelist()
def create_api_log(res, action=None, ref_doctype=None, ref_docname=None):
	"""Can create API log From response

	Args:
	                res (response object): It is used to obtain an API response.
	                request_from (str): It is optional for the purposes of the API...
	"""
	if not isinstance(res, Response):
		return

	try:
		log_doc = frappe.new_doc("India Banking Request Log")
		log_doc.action = action
		log_doc.url = res.request.url
		log_doc.method = res.request.method
		log_doc.header = format_with_indent(res.request.headers)
		log_doc.payload = format_with_indent(res.request.body)
		log_doc.response = format_with_indent(res.text)
		log_doc.status_code = res.status_code
		log_doc.reference_doctype = ref_doctype
		log_doc.reference_docname = ref_docname
		log_doc.save()

	except Exception:
		frappe.log_error(
			title="Error in creating API Log", message=frappe.get_traceback()
		)
	else:
		frappe.db.commit()
		return log_doc.name
