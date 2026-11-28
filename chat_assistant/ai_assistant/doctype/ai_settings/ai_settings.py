from frappe.model.document import Document


class AISettings(Document):
	def validate(self):
		from chat_assistant.assistant import guard
		guard.validate_masked(self.get("masked_fields"))
