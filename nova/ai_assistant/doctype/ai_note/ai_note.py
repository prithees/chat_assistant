from frappe.model.document import Document


class AINote(Document):
	def validate(self):
		from nova.assistant import notes
		notes.validate_note(self)

	def on_update(self):
		from nova.assistant import notes
		notes.clear()

	def on_trash(self):
		from nova.assistant import notes
		notes.clear()
