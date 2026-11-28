from frappe.model.document import Document


class AIProposal(Document):
	"""A change the assistant proposed, kept until it is approved, rejected or expires. Written only by the assistant's own code."""
