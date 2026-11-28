from frappe.model.document import Document


class AIPin(Document):
	def on_trash(self):
		from chat_assistant.api import pin
		pin.remove_block(self)
