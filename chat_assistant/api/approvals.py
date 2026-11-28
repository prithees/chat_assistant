"""Approvals: the changes the assistant proposed to this person that are still waiting, wherever they were proposed.

Approving or rejecting goes through the chat's own confirm and decline, so the same single use, owner check and fresh
re-check of the record apply. Each open proposal is checked here too, so a card that would be refused says why first."""

import frappe
from frappe.utils import format_datetime, now_datetime, pretty_date

from chat_assistant.assistant import actions

SHOWN = 20


@frappe.whitelist()
def mine():
	if not frappe.db.table_exists(actions.PROPOSAL):
		return []
	rows = frappe.get_all(actions.PROPOSAL, filters={"user": frappe.session.user, "status": "Open", "expires_on": (">", now_datetime())},
		fields=["name", "title", "card", "store", "expires_on", "creation", "reference_doctype", "reference_name"], order_by="creation desc", limit_page_length=SHOWN)
	out = []
	for row in rows:
		card = frappe.parse_json(row.card or "{}") or {}
		store = frappe.parse_json(row.store or "{}") or {}
		store["id"] = row.name
		out.append({"id": row.name, "title": row.title, "rows": card.get("rows") or [], "tables": card.get("tables") or [], "note": card.get("note"),
			"proposed": pretty_date(row.creation), "expires": format_datetime(row.expires_on, "d MMM, h:mm a"),
			"reference_doctype": row.reference_doctype, "reference_name": row.reference_name, "problem": actions.problem(store)})
	return out


@frappe.whitelist()
def count():
	if not frappe.db.table_exists(actions.PROPOSAL):
		return {"open": 0}
	return {"open": frappe.db.count(actions.PROPOSAL, {"user": frappe.session.user, "status": "Open", "expires_on": (">", now_datetime())})}
