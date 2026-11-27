"""Templates: models of snaps applied to a directory of files to create the snaps.

A :class:`SnapTemplate` describes the boards, the elements and the ratings of the snaps. The
elements display files found in a content directory with patterns (``"{sub}_axial.png"``): the
named fields of the patterns become variables, used to create a snap per subject, a board or an
element per file... and in the texts of the snaps. Python functions (hooks), referred to by the
template, can extract variables from the matched files or create the files to display.

See :doc:`/developers/templates` for the details and examples.
"""

from snapcheck.template.engine import MatchReport, SnapSummary
from snapcheck.template.errors import TemplateError
from snapcheck.template.hooks import MatchContext, json_sidecar
from snapcheck.template.io import load_template, save_template
from snapcheck.template.model import BoardTemplate, ElementTemplate, SnapTemplate, Source
from snapcheck.template.pattern import Pattern

__all__ = [
    "BoardTemplate",
    "ElementTemplate",
    "MatchContext",
    "MatchReport",
    "Pattern",
    "SnapSummary",
    "SnapTemplate",
    "Source",
    "TemplateError",
    "json_sidecar",
    "load_template",
    "save_template",
]
