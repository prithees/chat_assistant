from frappe.model.document import Document


class AITrigger(Document):
	def validate(self):
		from chat_assistant.assistant import triggers
		triggers.validate_trigger(self)

	def on_update(self):
		from chat_assistant.assistant import triggers
		triggers.clear()

	def on_trash(self):
		from chat_assistant.assistant import triggers
		triggers.clear()
