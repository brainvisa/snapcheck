"""The classes of a template: the snap, boards and elements to create from a content directory."""

import tempfile
from dataclasses import dataclass, field
from typing import Any

from lepton_common.objects import Serializable
from snapcheck.snap.elements import AbstractElement, Element, FileElement, ImageElement
from snapcheck.snap.rating import Rating
from snapcheck.template.errors import TemplateError
from snapcheck.template.hooks import hook_reference
from snapcheck.template.pattern import Pattern


def _as_list(value: list[str] | str | None) -> list[str] | None:
    if value is None:
        return None
    return [value] if isinstance(value, str) else list(value)


@dataclass
class Source(Serializable):
    """The file(s) displayed by an element, found in the content directory.

    Parameters
    ----------
    pattern : str
        Path of the file relative to the content directory, with named fields (ex:
        ``"{sub}_axial.png"``), see :mod:`snapcheck.template.pattern`. The variables already set
        (by ``group_by``, ``repeat_by``, the enclosing elements or the variables given to
        :meth:`SnapTemplate.instantiate`) are replaced by their value: the other fields must match
        exactly one file.
    on_match : str or callable or None
        Hook called for each matched file, returning variables to use in the template (see
        :mod:`snapcheck.template.hooks`). A function is replaced by its reference.
    render : str or callable or None
        Hook creating the file to display from the matched file (ex: a screenshot of a NIfTI
        image). By default, the matched file is displayed.
    output : str or None
        When ``render`` returns several files (a dict), the key of the file to display.
    optional : bool
        If True, the element is removed when no file matches, instead of being an error.
    """

    pattern: str = ""
    on_match: str | None = None
    render: str | None = None
    output: str | None = None
    optional: bool = False

    def __post_init__(self):
        self.on_match = hook_reference(self.on_match)
        self.render = hook_reference(self.render)
        if not self.pattern:
            raise TemplateError("A source needs a pattern")
        self.compiled  # noqa: B018 - check the pattern

    @property
    def compiled(self) -> Pattern:
        """The compiled :attr:`pattern`."""
        compiled = self.__dict__.get("_compiled")
        if compiled is None or compiled.text != self.pattern:
            compiled = Pattern(self.pattern)
            self.__dict__["_compiled"] = compiled
        return compiled


@dataclass
class ElementTemplate(Serializable):
    """An element to create, possibly repeated, displaying a file of the content directory.

    Parameters
    ----------
    element : AbstractElement or None
        The element to create (copied). Its texts (``title``, ``content`` when it is a text) and the
        ``id``, ``name`` and ``description`` of its intended ratings can contain variables:
        ``"{sub}"``. By default an :class:`~snapcheck.snap.elements.ImageElement` if there is a
        source, else an :class:`~snapcheck.snap.elements.Element`.
    source : Source or str or None
        The file displayed by the element, which must then be a
        :class:`~snapcheck.snap.elements.FileElement`. A string is the pattern of the source.
    repeat_by : list of str or str or None
        Variables to repeat the element by: one element is created per value found in the
        content directory (for the sources of this element and of its content).
    content : list
        The content of the element (an :class:`~snapcheck.snap.elements.Element` or a
        :class:`~snapcheck.snap.elements.RowElement`): element templates, elements or texts. If
        empty, the content of ``element`` is kept.
    """

    element: AbstractElement | None = None
    source: Source | str | None = None
    repeat_by: list[str] | str | None = None
    content: list = field(default_factory=list)

    def __post_init__(self):
        if isinstance(self.source, str):
            self.source = Source(pattern=self.source)
        self.repeat_by = _as_list(self.repeat_by)
        self.content = list(self.content or [])
        if self.element is None:
            self.element = ImageElement() if self.source is not None else Element()
        if self.source is not None and not isinstance(self.element, FileElement):
            raise TemplateError(f"An element with a source must be a FileElement, not {type(self.element).__name__}")
        if self.content and not isinstance(self.element, Element):
            raise TemplateError(
                f"Only an Element or a RowElement can have a content, not {type(self.element).__name__}"
            )


@dataclass
class BoardTemplate(Serializable):
    """A board to create, possibly repeated.

    Parameters
    ----------
    title, description : str
        Title and description of the board, they can contain variables.
    style : dict
        CSS style of the board.
    elements : list
        The elements of the board: :class:`ElementTemplate`, elements (copied, their texts can
        contain variables) or texts.
    repeat_by : list of str or str or None
        Variables to repeat the board by: one board is created per value found in the content
        directory, for the sources of its elements.
    """

    title: str = "Untitled Board"
    description: str = ""
    style: dict[str, str] = field(default_factory=dict)
    elements: list = field(default_factory=list)
    repeat_by: list[str] | str | None = None

    def __post_init__(self):
        self.repeat_by = _as_list(self.repeat_by)
        self.elements = list(self.elements or [])
        self.style = dict(self.style or {})


@dataclass
class SnapTemplate(Serializable):
    """A model of snap: the boards, elements and ratings to create from a content directory.

    Parameters
    ----------
    id : str
        Identifier of the template, stored in the metadata of the snaps (``metadata["template"]``).
    version : str
        Version of the template, also stored in the snaps.
    title, description : str
        Title and description of the snaps, they can contain variables.
    metadata : dict
        Metadata of the snaps, the strings can contain variables.
    ratings : list of Rating
        Ratings of the snaps that are not intended by an element. Their ``id``, ``name`` and
        ``description`` can contain variables.
    boards : list of BoardTemplate
        The boards of the snaps.
    group_by : list of str or str or None
        Variables that are the same for all the files of a snap: one snap is created per value.
        ``[]`` creates a single snap. By default (None), all the fields of the patterns that are
        not used by a ``repeat_by``: a template with a single source creates a snap per file.
    filename : str or None
        Name of the snap files (with variables). By default, the values of the ``group_by``
        variables joined with ``_``.
    variables : dict
        Default variables, overridden by the ones given to :meth:`instantiate`. Like them, they
        also restrict the files matched by the patterns that use them.

    See :doc:`/developers/templates` for the details and examples.
    """

    id: str = ""
    version: str = "1.0"
    title: str = ""
    description: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    ratings: list[Rating] = field(default_factory=list)
    boards: list[BoardTemplate] = field(default_factory=list)
    group_by: list[str] | str | None = None
    filename: str | None = None
    variables: dict[str, Any] = field(default_factory=dict)

    # Directory where the template file has been extracted (static content), and where the relative
    # python files of the hooks are searched
    _dir: tempfile.TemporaryDirectory | None = None
    _base_dir: str | None = None

    def __post_init__(self):
        self.group_by = _as_list(self.group_by)
        self.metadata = dict(self.metadata or {})
        self.ratings = list(self.ratings or [])
        self.boards = list(self.boards or [])
        self.variables = dict(self.variables or {})

    def instantiate(
        self,
        root: str,
        variables: dict[str, Any] | None = None,
        work_dir: str | None = None,
        output_dir: str | None = None,
        strict: bool = True,
    ) -> list:
        """Create the snaps from a content directory.

        The paths of the files stay the original ones (or the ones of the rendered files) until the
        snaps are saved: :meth:`Snap.save <snapcheck.snap.snap.Snap.save>` copies them in the
        snap files.

        Parameters
        ----------
        root : str
            The content directory.
        variables : dict or None
            Variables, added to :attr:`variables`. A variable used by a pattern restricts the files
            it matches (ex: ``{"sub": "sub01"}`` creates only the snap of ``sub01``).
        work_dir : str or None
            Directory of the files created by the ``render`` hooks. By default, a temporary
            directory, removed when all the snaps are deleted.
        output_dir : str or None
            If given, the snaps are saved in this directory (see :attr:`filename`).
        strict : bool
            If True (default), raise a :class:`TemplateError` listing all the problems (missing or
            ambiguous files). If False, warn and skip the elements concerned.

        Returns
        -------
        list of Snap
            The snaps, in the order of the ``group_by`` values. Their file name is in
            ``snap.metadata["template"]["filename"]``.

        Raises
        ------
        TemplateError
            If the template is invalid, or if a file is missing or ambiguous (with ``strict``).
        """
        from snapcheck.template.engine import Instantiation

        run = Instantiation(self, root, variables, work_dir=work_dir, dry_run=False, strict=strict)
        snaps = run.run()
        if output_dir is not None:
            from os import makedirs
            from os.path import join

            makedirs(output_dir, exist_ok=True)
            for snap in snaps:
                snap.save(join(output_dir, snap.metadata["template"]["filename"]))
        return snaps

    def match(self, root: str, variables: dict[str, Any] | None = None):
        """Check the template on a content directory without creating the files (dry run).

        The ``on_match`` hooks are called, not the ``render`` ones.

        Returns
        -------
        MatchReport
            The snaps that would be created, with their files, and the problems found.
        """
        from snapcheck.template.engine import Instantiation

        run = Instantiation(self, root, variables, dry_run=True, strict=False)
        run.run()
        return run.report

    def save(self, path: str):
        """Save the template in a ``.snpt`` file, see :func:`~snapcheck.template.io.save_template`."""
        from snapcheck.template.io import save_template

        save_template(self, path)
