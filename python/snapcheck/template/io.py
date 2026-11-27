"""Template files: a python file defining a template, or a ``.snpt`` file.

A ``.snpt`` file is a zip archive containing:

- ``template.json``: the template serialized in JSON. The hooks are stored as references
  (``"module:function"`` or ``"file.py:function"``), never as code;
- ``content/``: a copy of the static files displayed by the template (ex: a logo, a reference
  image), the files of the content directory being given when the template is applied.
"""

import json
import os.path as op
import tempfile
import zipfile
from pathlib import Path

from snapcheck.snap.elements import AbstractElement, Element, FileElement
from snapcheck.template.errors import TemplateError
from snapcheck.template.hooks import _load_file_module, portable_reference
from snapcheck.template.model import BoardTemplate, ElementTemplate, SnapTemplate

_JSON_NAME = "template.json"


def _static_file_elements(node):
    """The file elements displaying a static file (without source) of a template node."""
    if isinstance(node, SnapTemplate):
        for board in node.boards:
            yield from _static_file_elements(board)
    elif isinstance(node, BoardTemplate):
        for element in node.elements:
            yield from _static_file_elements(element)
    elif isinstance(node, ElementTemplate):
        if node.source is None:
            yield from _static_file_elements(node.element)
        for child in node.content:
            yield from _static_file_elements(child)
    elif isinstance(node, list):
        for item in node:
            yield from _static_file_elements(item)
    elif isinstance(node, AbstractElement):
        if isinstance(node, FileElement) and node.src:
            yield node
        if isinstance(node, Element):
            yield from _static_file_elements(node.content)


def save_template(template: SnapTemplate, path: str):
    """Save a template in a ``.snpt`` file.

    The static files are copied in the archive. The hooks are saved as references, the paths of
    the python files being made relative to the directory of the ``.snpt`` file.

    Raises
    ------
    TemplateError
        If a hook cannot be saved: a function defined in a script (``__main__``), a lambda or a
        nested function. Move it to an importable module or to a python file.
    """
    from snapcheck.template.engine import iter_sources

    dest_dir = op.dirname(op.abspath(path))
    # Work on a copy: the template keeps its paths
    saved = SnapTemplate.from_dict(template.to_dict(compress=True))
    for source in iter_sources(saved):
        source.on_match = source.on_match and portable_reference(source.on_match, dest_dir)
        source.render = source.render and portable_reference(source.render, dest_dir)

    with tempfile.TemporaryDirectory(prefix="snapcheck_template_") as tmp_dir:
        tracker = {}
        for element in _static_file_elements(saved):
            element.export_to_local(tmp_dir, "content", tracker)
        saved.to_json(op.join(tmp_dir, _JSON_NAME))
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(Path(tmp_dir).rglob("*")):
                if file.is_file():
                    archive.write(file, file.relative_to(tmp_dir).as_posix())


def load_template(path: str, attribute: str = "template") -> SnapTemplate:
    """Load a template from a python file or a ``.snpt`` file.

    Parameters
    ----------
    path : str
        - a python file (``.py``) defining the template in the variable ``attribute``, or a
          function with this name returning it. The relative python files of its hooks are
          searched in its directory;
        - a ``.snpt`` file (see :func:`save_template`). It is extracted in a temporary directory,
          kept as long as the template and the snaps created from it.
    attribute : str
        Name of the template in a python file.

    Raises
    ------
    TemplateError
        If the file is not a valid template.
    """
    path = op.abspath(path)
    if not op.isfile(path):
        raise TemplateError(f"The template file does not exist: {path}")

    if path.endswith(".py"):
        module = _load_file_module(path)
        template = getattr(module, attribute, None)
        if callable(template) and not isinstance(template, SnapTemplate):
            template = template()
        if not isinstance(template, SnapTemplate):
            raise TemplateError(f"{path} defines no SnapTemplate named {attribute!r}")
        if template._base_dir is None:
            template._base_dir = op.dirname(path)
        return template

    tmp_dir = tempfile.TemporaryDirectory(prefix="snapcheck_template_load_")
    try:
        with zipfile.ZipFile(path) as archive:
            archive.extractall(tmp_dir.name)
        with open(op.join(tmp_dir.name, _JSON_NAME)) as f:
            data = json.load(f)
        template = SnapTemplate.from_dict(data)
    except (zipfile.BadZipFile, FileNotFoundError, json.JSONDecodeError, KeyError, AttributeError) as e:
        tmp_dir.cleanup()
        raise TemplateError(f"{path} is not a valid template file: {e}") from e
    if not isinstance(template, SnapTemplate):
        tmp_dir.cleanup()
        raise TemplateError(f"{path} is not a valid template file")

    template._dir = tmp_dir
    template._base_dir = op.dirname(path)
    for element in _static_file_elements(template):
        if element.is_local:
            element.src = op.join(tmp_dir.name, element.src)
            element.is_local = False
    return template
