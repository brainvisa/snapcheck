"""The python functions called by the templates (hooks), and their references.

A template never contains python code: the hooks are stored as **references**, resolved when the
template is applied:

- ``"package.module:function"``: a function of an importable module;
- ``"path/to/hooks.py:function"``: a function of a python file. A relative path is relative to the
  directory of the template file.

A function can also be given directly when creating a template in python: it is replaced by its
reference. A function defined in a script (module ``__main__``), a lambda or a nested function can
be used, but the template cannot be saved (its reference would not be resolvable later).

Two kinds of hooks are called with a :class:`MatchContext`:

- ``on_match(ctx) -> dict | None``: called for each file matched by a source, returns variables
  to use in the template (ex: read from a sidecar JSON file). It must be fast: it is called during
  the dry run too.
- ``render(ctx) -> path | dict[str, path]``: creates the file(s) to display from the matched file
  (ex: a screenshot of a NIfTI image), in :attr:`MatchContext.work_dir`. It is called only for the
  files used by the snaps, once per file.

.. warning:: Applying a template runs the functions it refers to: only use trusted templates.
"""

import importlib
import importlib.util
import json
import os.path as op
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from snapcheck.template.errors import TemplateError

# Functions given directly (by reference), so that the ones defined in a script can be resolved
_IN_MEMORY: dict[str, Callable] = {}
# Modules loaded from a file: module name -> absolute path of the file
_FILE_MODULES: dict[str, str] = {}


def _is_file_reference(module: str) -> bool:
    return module.endswith(".py")


def hook_reference(hook: Callable | str | None) -> str | None:
    """Return the reference of a hook: a ``"module:function"`` or ``"file.py:function"`` string.

    Parameters
    ----------
    hook : callable, str or None
        A function or a reference (returned as is).

    Raises
    ------
    TemplateError
        If the reference has no ``:``.
    """
    if hook is None or isinstance(hook, str):
        if hook is not None and ":" not in hook:
            raise TemplateError(f"Invalid hook reference {hook!r}: expected 'module:function' or 'file.py:function'")
        return hook
    if not callable(hook):
        raise TemplateError(f"A hook must be a function or a reference, not {hook!r}")
    module = getattr(hook, "__module__", None) or "__main__"
    qualname = getattr(hook, "__qualname__", None) or getattr(hook, "__name__", repr(hook))
    if module in _FILE_MODULES:
        module = _FILE_MODULES[module]
    ref = f"{module}:{qualname}"
    if not is_portable(ref):
        # Several lambdas or nested functions have the same name: make the reference unique
        ref = f"{ref}#{id(hook)}" if "<" in qualname else ref
    _IN_MEMORY[ref] = hook
    return ref


def is_portable(ref: str) -> bool:
    """Return True if the reference can be resolved in another python process (it can be saved)."""
    module, _, qualname = ref.partition(":")
    return module != "__main__" and "<" not in qualname and "#" not in ref


def _load_file_module(path: str):
    """Import a python file as a module (once)."""
    path = op.realpath(path)
    for name, file in _FILE_MODULES.items():
        if file == path:
            return sys.modules[name]
    if not op.isfile(path):
        raise TemplateError(f"The python file of a hook does not exist: {path}")
    name = f"snapcheck_template_hooks_{len(_FILE_MODULES)}_{Path(path).stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    _FILE_MODULES[name] = path
    try:
        spec.loader.exec_module(module)
    except Exception:
        del sys.modules[name], _FILE_MODULES[name]
        raise
    return module


def resolve_hook(ref: str, base_dir: str | None = None) -> Callable:
    """Return the function of a hook reference.

    Parameters
    ----------
    ref : str
        The reference, see :func:`hook_reference`.
    base_dir : str or None
        Directory of the relative python files (the directory of the template file).

    Raises
    ------
    TemplateError
        If the module, the file or the function cannot be found.
    """
    if ref in _IN_MEMORY:
        return _IN_MEMORY[ref]
    module_name, _, qualname = ref.partition(":")
    if not is_portable(ref):
        raise TemplateError(
            f"The hook {ref!r} is not available: it was defined in a script or is a lambda. "
            "Move it to an importable module or to a python file next to the template."
        )
    try:
        if _is_file_reference(module_name):
            path = module_name if op.isabs(module_name) else op.join(base_dir or ".", module_name)
            obj = _load_file_module(path)
        else:
            obj = importlib.import_module(module_name)
        for attr in qualname.split("."):
            obj = getattr(obj, attr)
    except (ImportError, AttributeError) as e:
        raise TemplateError(f"Cannot resolve the hook {ref!r}: {e}") from e
    if not callable(obj):
        raise TemplateError(f"The hook {ref!r} is not callable")
    return obj


def portable_reference(ref: str, dest_dir: str) -> str:
    """Return the reference to save in a template file written in ``dest_dir``.

    The paths of the python files are made relative to ``dest_dir`` when possible.

    Raises
    ------
    TemplateError
        If the reference cannot be saved (see :func:`is_portable`).
    """
    if not is_portable(ref):
        func = _IN_MEMORY.get(ref)
        name = getattr(func, "__name__", ref)
        raise TemplateError(
            f"The hook {name!r} cannot be saved in a template file: it is defined in a script (__main__), "
            "or is a lambda or a nested function. Move it to an importable module or to a python file, "
            "and refer to it as 'module:function' or 'file.py:function'."
        )
    module, _, qualname = ref.partition(":")
    if _is_file_reference(module) and op.isabs(module):
        try:
            module = op.relpath(module, dest_dir)
        except ValueError:  # Other drive on Windows
            pass
    return f"{module}:{qualname}"


@dataclass
class MatchContext:
    """What the hooks receive about a matched file.

    Attributes
    ----------
    path : Path
        Absolute path of the matched file.
    root : Path
        The content directory the template is applied to.
    variables : dict
        The variables: the fields of the pattern, the variables of the enclosing snap, boards and
        elements, the variables given to :meth:`SnapTemplate.instantiate
        <snapcheck.template.SnapTemplate.instantiate>` and, for ``render``, the variables returned
        by ``on_match``.
    work_dir : Path
        Directory where ``render`` writes the files it creates. It is shared by all the hooks of an
        instantiation: use :meth:`output` to get unique names.
    """

    path: Path
    root: Path
    variables: dict[str, Any] = field(default_factory=dict)
    work_dir: Path | None = None

    @property
    def relpath(self) -> str:
        """Path of the matched file relative to the content directory."""
        return self.path.relative_to(self.root).as_posix()

    @property
    def stem(self) -> str:
        """Name of the matched file without all its extensions (``sub01.nii.gz`` -> ``sub01``)."""
        return self.path.name.split(".")[0] if not self.path.name.startswith(".") else self.path.name

    def sidecar(self, ext: str = ".json") -> Path:
        """Path of a file next to the matched file, with the same stem: ``sub01.nii.gz`` -> ``sub01.json``."""
        return self.path.with_name(self.stem + ext)

    def read_sidecar(self, ext: str = ".json") -> dict | None:
        """Read the sidecar JSON file (see :meth:`sidecar`), None if there is none."""
        path = self.sidecar(ext)
        if not path.is_file():
            return None
        with open(path) as f:
            return json.load(f)

    def output(self, suffix: str) -> Path:
        """Return a path in :attr:`work_dir` for a created file: the relative path of the matched file
        with its extensions replaced by ``suffix`` (ex: ``sub01/dwi.nii.gz`` -> ``sub01/dwi_axial.png``
        for ``"_axial.png"``). Its directory is created."""
        if self.work_dir is None:
            raise TemplateError("No work directory: the files are not rendered during a dry run")
        relative = Path(self.relpath)
        path = self.work_dir / relative.parent / (self.stem + suffix)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path


def json_sidecar(ctx: MatchContext) -> dict:
    """An ``on_match`` hook returning the values of the sidecar JSON file (BIDS style).

    For ``sub01_dwi.nii.gz``, the keys of ``sub01_dwi.json`` become variables (ex: ``{EchoTime}``).
    Nothing is returned if there is no sidecar file. Use it with the reference
    ``"snapcheck.template.hooks:json_sidecar"``.
    """
    data = ctx.read_sidecar() or {}
    return {k: v for k, v in data.items() if isinstance(k, str)}
