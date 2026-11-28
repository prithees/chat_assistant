import frappe

from chat_assistant.assistant import guard, validations


@frappe.whitelist(methods=["POST"])
def write(doctype, rule):
	frappe.only_for("System Manager")
	guard.start()
	return validations.write(guard.text(doctype, "Document Type", 140, required=True), guard.text(rule, "Rule", 1000, required=True))


@frappe.whitelist(methods=["POST"])
def test(doctype, condition):
	frappe.only_for("System Manager")
	result = validations.test(guard.text(doctype, "Document Type", 140, required=True), guard.text(condition, "Block When", 4000, required=True))
	frappe.db.rollback()
	return result
