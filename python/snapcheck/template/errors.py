"""Errors of the templates."""


class TemplateError(ValueError):
    """A template is invalid, or cannot be applied to a content directory.

    Attributes
    ----------
    problems : list of str
        All the problems found (missing or ambiguous files...), when there are several.
    """

    def __init__(self, message: str, problems: list[str] | None = None):
        self.problems = problems or [message]
        super().__init__(message)
