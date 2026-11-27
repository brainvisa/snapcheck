"""Instantiation of a template on a content directory: the snaps, boards and elements are created by
binding the variables level by level (snap, boards, elements)."""

import copy
import os
import re
import string
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from warnings import warn

from snapcheck.snap.board import Board
from snapcheck.snap.elements import AbstractElement, Element
from snapcheck.snap.rating import Rating
from snapcheck.snap.snap import Snap
from snapcheck.template.errors import TemplateError
from snapcheck.template.hooks import MatchContext, resolve_hook
from snapcheck.template.model import BoardTemplate, ElementTemplate, SnapTemplate, Source

_SERIALIZABLE_TYPES = (str, int, float, bool, type(None))


def _natural_key(value: str):
    """Sort "sub2" before "sub10"."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"(\d+)", str(value))]


def format_text(text: Any, variables: dict, where: str) -> Any:
    """Replace the ``{variables}`` of a text (str.format syntax). Other values are returned as is.

    Raises
    ------
    TemplateError
        If a variable is unknown or the text is not a valid format string.
    """
    if not isinstance(text, str) or "{" not in text and "}" not in text:
        return text
    try:
        return string.Formatter().vformat(text, (), variables)
    except KeyError as e:
        raise TemplateError(
            f"{where}: unknown variable {e} in {text!r}. Available variables: {', '.join(sorted(variables)) or 'none'}"
            " (write '{{' and '}}' for literal braces)"
        ) from e
    except (ValueError, IndexError, AttributeError, TypeError) as e:
        raise TemplateError(f"{where}: invalid text {text!r}: {e} (write '{{{{' and '}}}}' for literal braces)") from e


def _format_data(data: Any, variables: dict, where: str) -> Any:
    """Format the strings of nested dicts and lists (the metadata)."""
    if isinstance(data, dict):
        return {k: _format_data(v, variables, where) for k, v in data.items()}
    if isinstance(data, list):
        return [_format_data(v, variables, where) for v in data]
    return format_text(data, variables, where)


def _format_rating(rating: Rating, variables: dict, where: str):
    where = f"{where}, rating {rating.id or rating.name!r}"
    rating.id = format_text(rating.id, variables, where)
    rating.name = format_text(rating.name, variables, where)
    rating.description = format_text(rating.description, variables, where)


def _format_element(element: Any, variables: dict, where: str, keep_content: bool = False) -> Any:
    """Format the texts of an element (in place) and of its content. Returns the formatted element or text."""
    if isinstance(element, str):
        return format_text(element, variables, where)
    if isinstance(element, list):
        return [_format_element(e, variables, where) for e in element]
    if not isinstance(element, AbstractElement):
        return element
    where = f"{where}, element {element.title!r}" if element.title else where
    element.title = format_text(element.title, variables, where)
    for rating in element.intended_ratings:
        _format_rating(rating, variables, where)
    for annotation in element.annotations:
        annotation.text = format_text(annotation.text, variables, where)
    if isinstance(element, Element) and not keep_content:
        element.content = _format_element(element.content, variables, where)
    return element


def _common_variables(collected: list[dict]) -> dict:
    """The variables that have the same value in all the dicts where they are."""
    common, conflicts = {}, set()
    for variables in collected:
        for k, v in variables.items():
            if k in common and common[k] != v:
                conflicts.add(k)
            common.setdefault(k, v)
    return {k: v for k, v in common.items() if k not in conflicts}


def iter_sources(node: Any):
    """All the sources of a template node (snap, board, element) and of its content."""
    if isinstance(node, SnapTemplate):
        for board in node.boards:
            yield from iter_sources(board)
    elif isinstance(node, BoardTemplate):
        for element in node.elements:
            yield from iter_sources(element)
    elif isinstance(node, ElementTemplate):
        if node.source is not None:
            yield node.source
        for child in node.content:
            yield from iter_sources(child)


def _repeat_variables(node: Any) -> list[str]:
    """All the ``repeat_by`` variables of a node and of its content."""
    result = []
    if isinstance(node, SnapTemplate):
        children = node.boards
    elif isinstance(node, BoardTemplate):
        children = node.elements
    elif isinstance(node, ElementTemplate):
        children = node.content
    else:
        return result
    for var in getattr(node, "repeat_by", None) or []:
        if var not in result:
            result.append(var)
    for child in children:
        for var in _repeat_variables(child):
            if var not in result:
                result.append(var)
    return result


def _constant_ratings(node: Any, repeated_by: list[str] | None = None, where: str = "") -> list[str]:
    """Warnings for the ratings with a constant id in a repeated board or element: they are shared."""
    warnings = []
    if isinstance(node, BoardTemplate):
        repeated_by = node.repeat_by or repeated_by
        where = f"board {node.title!r}"
        children = node.elements
    elif isinstance(node, (ElementTemplate, AbstractElement)):
        element = node.element if isinstance(node, ElementTemplate) else node
        repeated_by = getattr(node, "repeat_by", None) or repeated_by
        if repeated_by:
            for rating in element.intended_ratings:
                if rating.id and "{" not in rating.id:
                    warnings.append(
                        f"{where}: the rating {rating.id!r} is in an element repeated by {repeated_by}, its id has no "
                        f"variable: it is shared by all the repetitions (use an id like '{rating.id}_{{{repeated_by[0]}}}' "
                        "to rate each one)"
                    )
        children = node.content if isinstance(node, ElementTemplate) else []
    else:
        return warnings
    for child in children:
        warnings.extend(_constant_ratings(child, repeated_by, where))
    return warnings


@dataclass
class SnapSummary:
    """A snap of a :class:`MatchReport`."""

    filename: str
    title: str
    variables: dict[str, Any]
    boards: list[str]
    files: list[str]


@dataclass
class MatchReport:
    """Result of :meth:`SnapTemplate.match <snapcheck.template.SnapTemplate.match>` (dry run).

    Attributes
    ----------
    root : str
        The content directory.
    snaps : list of SnapSummary
        The snaps that would be created: file name, title, variables, titles of the boards and
        files used (relative to ``root``).
    problems : list of str
        The errors (missing or ambiguous files): :meth:`instantiate
        <snapcheck.template.SnapTemplate.instantiate>` would fail.
    warnings : list of str
        Possible mistakes (ex: a rating shared by repeated elements).
    unused : list of str
        Files matched by a pattern but used by no snap.
    """

    root: str
    snaps: list[SnapSummary] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unused: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True if there is no problem."""
        return not self.problems

    def __str__(self):
        lines = [f"{len(self.snaps)} snap(s) from {self.root}"]
        for snap in self.snaps:
            lines.append(f"- {snap.filename}: {snap.title!r}, {len(snap.boards)} board(s), {len(snap.files)} file(s)")
            lines.extend(f"    {f}" for f in snap.files)
        for title, items in (("Problems", self.problems), ("Warnings", self.warnings), ("Unused files", self.unused)):
            if items:
                lines.append(f"{title} ({len(items)}):")
                lines.extend(f"- {item}" for item in items)
        return "\n".join(lines)


class Instantiation:
    """Apply a template on a content directory, see :meth:`SnapTemplate.instantiate
    <snapcheck.template.SnapTemplate.instantiate>`."""

    def __init__(
        self,
        template: SnapTemplate,
        root: str,
        variables: dict | None = None,
        work_dir: str | None = None,
        dry_run: bool = False,
        strict: bool = True,
    ):
        self.template = template
        self.root = Path(root).absolute()
        if not self.root.is_dir():
            raise TemplateError(f"The content directory does not exist: {root}")
        self.variables = {**template.variables, **(variables or {})}
        self.dry_run = dry_run
        self.strict = strict
        self.base_dir = template._base_dir or os.getcwd()
        self.sources = list(iter_sources(template))
        self.report = MatchReport(root=str(self.root))

        self._work_dir_arg = work_dir
        self._work_dir: Path | None = None
        self._resources: list = [template._dir] if template._dir is not None else []

        self._files: list[str] | None = None
        self._matches: dict = {}
        self._on_match: dict = {}
        self._render: dict = {}
        self._used: set[str] = set()
        self._snap_files: list[str] = []

        # Check the references of the hooks before using the files
        for source in self.sources:
            for ref in (source.on_match, source.render):
                if ref is not None:
                    resolve_hook(ref, self.base_dir)

    # Files and matches
    @property
    def max_depth(self) -> int:
        """Number of directory levels to scan: the number of ``/`` in the patterns."""
        return max((s.pattern.count("/") for s in self.sources), default=0)

    @property
    def files(self) -> list[str]:
        """The files of the content directory (relative paths), listed once."""
        if self._files is None:
            files = []
            root_depth = len(self.root.parts)
            for dirpath, dirnames, filenames in os.walk(self.root):
                rel = Path(dirpath).relative_to(self.root)
                if len(Path(dirpath).parts) - root_depth >= self.max_depth:
                    dirnames.clear()
                files.extend((rel / f).as_posix() for f in filenames)
            self._files = sorted(files, key=_natural_key)
        return self._files

    def matches(self, source: Source, bound: dict) -> list[tuple[str, dict]]:
        """The files matched by a source with the variables ``bound``: (relative path, field values)."""
        pattern = source.compiled
        key = (id(source), tuple(sorted((k, str(v)) for k, v in bound.items() if k in pattern.fields)))
        if key not in self._matches:
            if all(f in bound for f in pattern.fields) and not any(c in source.pattern for c in "*?"):
                # Fully known path: no need to list the directory
                path = pattern.format(bound)
                found = [(path, pattern.match(path, bound))] if (self.root / path).is_file() else []
            else:
                regex = pattern.regex(bound)
                found = [(f, pattern.match(f, bound)) for f in self.files if regex.fullmatch(f)]
            self._matches[key] = found
        return self._matches[key]

    def values(self, keys: list[str], bound: dict, sources: list[Source], where: str) -> list[dict]:
        """The values of the variables ``keys`` found in the files of the ``sources``.

        The values are united for the sources having the same variables, and joined between the
        sources having different variables (a product if they have none in common).
        """
        keys = [k for k in keys if k not in bound]
        if not keys:
            return [{}]
        projections: dict[tuple, set] = {}
        for source in sources:
            source_keys = tuple(k for k in keys if k in source.compiled.fields)
            if source_keys:
                values = projections.setdefault(source_keys, set())
                values.update(tuple(fields[k] for k in source_keys) for _, fields in self.matches(source, bound))
        missing = [k for k in keys if not any(k in source_keys for source_keys in projections)]
        if missing:
            raise TemplateError(f"{where}: the variable(s) {', '.join(missing)} are in no pattern of its sources")
        result = [{}]
        for source_keys, values in projections.items():
            result = [
                {**t, **d}
                for t in result
                for d in (dict(zip(source_keys, v, strict=True)) for v in values)
                if all(t.get(k, d[k]) == d[k] for k in d)
            ]
        unique = {tuple(t[k] for k in keys): t for t in result}
        return [unique[k] for k in sorted(unique, key=lambda t: [_natural_key(v) for v in t])]

    # Hooks
    def call_on_match(self, source: Source, relpath: str, variables: dict, where: str) -> dict:
        if source.on_match is None:
            return {}
        key = (source.on_match, relpath)
        if key not in self._on_match:
            ctx = MatchContext(self.root / relpath, self.root, dict(variables), self.work_dir)
            result = resolve_hook(source.on_match, self.base_dir)(ctx)
            if result is not None and not isinstance(result, dict):
                raise TemplateError(f"{where}: the on_match hook {source.on_match!r} must return a dict or None")
            self._on_match[key] = dict(result or {})
        return self._on_match[key]

    @property
    def work_dir(self) -> Path | None:
        if self.dry_run:
            return None
        if self._work_dir is None:
            if self._work_dir_arg is None:
                tmp = tempfile.TemporaryDirectory(prefix="snapcheck_template_")
                self._resources.append(tmp)
                self._work_dir = Path(tmp.name)
            else:
                self._work_dir = Path(self._work_dir_arg).absolute()
                self._work_dir.mkdir(parents=True, exist_ok=True)
        return self._work_dir

    def render(self, source: Source, relpath: str, variables: dict, where: str) -> str | None:
        """The path of the file to display, created by the render hook if there is one."""
        path = self.root / relpath
        if source.render is None or self.dry_run:
            return str(path)
        key = (source.render, relpath)
        if key not in self._render:
            ctx = MatchContext(path, self.root, dict(variables), self.work_dir)
            self._render[key] = resolve_hook(source.render, self.base_dir)(ctx)
        result = self._render[key]
        if isinstance(result, dict):
            if source.output is None:
                raise TemplateError(
                    f"{where}: the render hook {source.render!r} returned several files ({', '.join(result)}), "
                    "choose one with the output of the source"
                )
            if source.output not in result:
                self.problem(
                    f"{where}: the render hook {source.render!r} created no {source.output!r} file for {relpath}"
                )
                return None
            result = result[source.output]
        if result is None or not Path(result).is_file():
            self.problem(f"{where}: the render hook {source.render!r} did not create a file for {relpath} ({result})")
            return None
        return str(Path(result).absolute())

    def problem(self, message: str):
        self.report.problems.append(message)

    # Expansion
    def expand_element(self, node: Any, bound: dict, where: str) -> tuple[list, list[dict]]:
        """Create the elements of a node: (elements, variables defined by their sources)."""
        if isinstance(node, ElementTemplate):
            if not node.repeat_by:
                return self._expand_one(node, bound, where)
            elements, collected = [], []
            for values in self.values(node.repeat_by, bound, list(iter_sources(node)), where):
                e, c = self._expand_one(node, {**bound, **values}, where)
                elements.extend(e)
                collected.extend(c)
            return elements, collected
        if isinstance(node, (AbstractElement, str)):
            return [_format_element(copy.deepcopy(node), bound, where)], []
        raise TemplateError(f"{where}: invalid element {node!r}")

    def _expand_one(self, node: ElementTemplate, bound: dict, where: str) -> tuple[list, list[dict]]:
        element = copy.deepcopy(node.element)
        variables = dict(bound)
        collected = []
        source = node.source
        if source is not None:
            found = self.matches(source, bound)
            if not found:
                if not source.optional:
                    self.problem(f"{where}: no file matches {source.compiled.format_partial(bound)!r}")
                return [], []
            if len(found) > 1:
                free = [f for f in source.compiled.fields if f not in bound]
                files = ", ".join(f for f, _ in found[:5]) + (", ..." if len(found) > 5 else "")
                hint = (
                    f"add {', '.join(free)} to a repeat_by or to the group_by" if free else "make the pattern stricter"
                )
                self.problem(f"{where}: {len(found)} files match {source.pattern!r} ({files}): {hint}")
                return [], []
            relpath, fields = found[0]
            local = {k: v for k, v in fields.items() if k not in bound}
            variables.update(local)
            hook_vars = self.call_on_match(source, relpath, variables, where)
            variables.update(hook_vars)
            local.update(hook_vars)
            src = self.render(source, relpath, variables, where)
            if src is None:
                return [], []
            element.src = src
            element.is_local = False
            self._used.add(relpath)
            self._snap_files.append(relpath)
            collected.append(local)
        if node.content:
            children = []
            for child in node.content:
                c, v = self.expand_element(child, variables, where)
                children.extend(c)
                collected.extend(v)
            element.content = children
        _format_element(element, variables, where, keep_content=bool(node.content))
        return [element], collected

    def expand_board(self, node: BoardTemplate, bound: dict) -> tuple[list[Board], list[dict]]:
        where = f"board {node.title!r}"
        boards, collected = [], []
        for values in self.values(node.repeat_by or [], bound, list(iter_sources(node)), where):
            variables = {**bound, **values}
            elements, board_collected = [], []
            for child in node.elements:
                e, c = self.expand_element(child, variables, where)
                elements.extend(e)
                board_collected.extend(c)
            context = {**_common_variables(board_collected), **variables}
            boards.append(
                Board(
                    title=format_text(node.title, context, where),
                    description=format_text(node.description, context, where),
                    style=dict(node.style),
                    elements=elements,
                )
            )
            collected.extend(board_collected)
        return boards, collected

    def group_keys(self, include_bound: bool = False) -> list[str]:
        """The variables creating the snaps: ``group_by``, or all the fields not repeated.

        With ``include_bound``, also the fields set by the variables (to name the snaps).
        """
        if self.template.group_by is not None:
            return list(self.template.group_by)
        repeated = set(_repeat_variables(self.template))
        keys = []
        for source in self.sources:
            for f in source.compiled.fields:
                if f not in repeated and (include_bound or f not in self.variables) and f not in keys:
                    keys.append(f)
        return keys

    def run(self) -> list[Snap]:
        """Create the snaps."""
        template = self.template
        self.report.warnings.extend(_constant_ratings_of(template))
        keys = self.group_keys()
        groups = self.values(keys, self.variables, self.sources, "the snap")
        if self.sources and all(not self.matches(s, self.variables) for s in self.sources):
            self.problem(f"no file of {self.root} matches the patterns of the template")
            groups = []
        snaps, filenames = [], set()
        for values in groups:
            self._snap_files = []
            variables = {**self.variables, **values}
            boards, collected = [], []
            for board_template in template.boards:
                b, c = self.expand_board(board_template, variables)
                boards.extend(b)
                collected.extend(c)
            context = {**_common_variables(collected), **variables}
            ratings = [copy.deepcopy(r) for r in template.ratings]
            for rating in ratings:
                _format_rating(rating, context, "the snap")
            filename = self._filename(self.group_keys(include_bound=True), variables, context, filenames)
            metadata = _format_data(copy.deepcopy(template.metadata), context, "the snap metadata")
            metadata["template"] = {
                "id": template.id,
                "version": template.version,
                "filename": filename,
                "variables": {k: v for k, v in variables.items() if isinstance(v, _SERIALIZABLE_TYPES)},
            }
            snap = Snap(
                title=format_text(template.title, context, "the snap title") or None,
                description=format_text(template.description, context, "the snap description") or None,
                metadata=metadata,
                ratings=ratings,
                boards=boards,
            )
            for rating in snap.ratings:
                rating.reset()
            # Keep the temporary directories (rendered files, static content) as long as the snap
            snap._resources = list(self._resources)
            snap._has_changed = False
            snaps.append(snap)
            self.report.snaps.append(
                SnapSummary(filename, snap.title or "", values, [b.title for b in boards], list(self._snap_files))
            )

        if self.dry_run:
            matched = {f for s in self.sources for f, _ in self.matches(s, self.variables)}
            self.report.unused = sorted(matched - self._used, key=_natural_key)
        elif self.report.problems:
            message = f"{len(self.report.problems)} problem(s) applying the template:\n- " + "\n- ".join(
                self.report.problems
            )
            if self.strict:
                raise TemplateError(message, list(self.report.problems))
            warn(message, stacklevel=3)
        return snaps

    def _filename(self, keys: list[str], values: dict, context: dict, used: set) -> str:
        if self.template.filename:
            name = format_text(self.template.filename, context, "the file name")
        else:
            name = "_".join(str(values[k]) for k in keys if k in values) or self.template.id or "snap"
        name = re.sub(r"[^\w.\-]+", "_", name).strip("_") or "snap"
        if not name.endswith(".snpk"):
            name += ".snpk"
        stem, i = name[: -len(".snpk")], 1
        while name in used:
            name = f"{stem}_{i}.snpk"
            i += 1
        used.add(name)
        return name


def _constant_ratings_of(template: SnapTemplate) -> list[str]:
    warnings = []
    for board in template.boards:
        warnings.extend(_constant_ratings(board))
    return warnings
