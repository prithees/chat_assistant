from frappe.model.document import Document


class AINote(Document):
	def validate(self):
		from chat_assistant.assistant import notes
		notes.validate_note(self)

	def on_update(self):
		from chat_assistant.assistant import notes
		notes.clear()

	def on_trash(self):
		from chat_assistant.assistant import notes
		notes.clear()
