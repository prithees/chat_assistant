from frappe.model.document import Document


class AIValidation(Document):
	def validate(self):
		from nova.assistant import validations
		validations.validate_rule(self)

	def on_update(self):
		from nova.assistant import validations
		validations.clear()

	def on_trash(self):
		from nova.assistant import validations
		validations.clear()
