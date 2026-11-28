from frappe.model.document import Document


class AIConversation(Document):
	def before_insert(self):
		self.user = self.owner
