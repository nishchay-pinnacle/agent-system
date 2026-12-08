"""Correctable tool input errors returned to the model."""


class ToolInputError(ValueError):
    """An argument or prerequisite the model can correct on its next turn."""
