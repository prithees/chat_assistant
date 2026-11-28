from frappe.model.document import Document


class AIWatch(Document):
	def validate(self):
		from chat_assistant.assistant import proactive
		proactive.validate_watch(self)
