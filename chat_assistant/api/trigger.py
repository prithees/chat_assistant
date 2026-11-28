import frappe

from chat_assistant.assistant import guard, triggers


@frappe.whitelist(methods=["POST"])
def test(name):
	frappe.only_for("System Manager")
	result = triggers.test(guard.text(name, "Trigger", 140, required=True))
	frappe.db.rollback()
	return result
