import json

import frappe
from frappe import _
from frappe.model.document import Document


class AIMemory(Document):
	def validate(self):
		try:
			steps = json.loads(self.steps or "[]")
		except Exception:
			frappe.throw(_("Steps must be valid JSON."))
		if not isinstance(steps, list) or not all(isinstance(step, dict) and step.get("tool") for step in steps):
			frappe.throw(_("Steps must be a list of {\"tool\": ..., \"args\": {...}}."))
		from chat_assistant.assistant import memory
		self.memory_key = memory.key(self.question)
		self.tables = ", ".join(memory.tables_of(steps))
