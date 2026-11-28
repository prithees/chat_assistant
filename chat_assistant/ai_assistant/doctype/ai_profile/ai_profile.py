from frappe.model.document import Document


class AIProfile(Document):
	def validate(self):
		from chat_assistant.assistant.profile import validate_profile
		validate_profile(self)

	def on_update(self):
		from chat_assistant.assistant.profile import forget
		forget()

	def on_trash(self):
		from chat_assistant.assistant.profile import forget
		forget()
