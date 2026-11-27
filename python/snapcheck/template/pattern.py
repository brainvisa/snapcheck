"""File name patterns with named fields, used by the sources of the templates.

A pattern is a path relative to the content directory, where the variable parts are named fields:

- ``{sub}``: any characters except ``/`` (at least one);
- ``{sub:sub\\d+}``: a field with its own regular expression;
- a field used several times must have the same value everywhere (``{sub}/{sub}_T1w.nii.gz``);
- ``*`` matches any characters except ``/`` and ``?`` a single one, without naming them;
- ``{{`` and ``}}`` are literal braces.

Examples
--------
>>> pattern = Pattern("{sub}_{view:axial|coro}.png")
>>> pattern.fields
('sub', 'view')
>>> pattern.match("sub01_axial.png")
{'sub': 'sub01', 'view': 'axial'}
>>> pattern.match("sub01_dwi.png") is None
True
>>> pattern.match("sub01_axial.png", {"sub": "sub02"}) is None
True
"""

import re
from functools import cache

from snapcheck.template.errors import TemplateError

_DEFAULT_FIELD_REGEX = r"[^/]+?"
_FIELD_NAME = re.compile(r"[A-Za-z_]\w*")


def _parse(text: str) -> list[tuple[str, str] | tuple[str, str, str]]:
    """Split a pattern in tokens: ("literal", text), ("glob", "*" or "?") and ("field", name, regex)."""
    tokens = []
    literal = ""
    i = 0
    while i < len(text):
        char = text[i]
        if text.startswith("{{", i) or text.startswith("}}", i):
            literal += char
            i += 2
        elif char == "{":
            # Find the closing brace, the regex of the field can contain braces: {run:\d{2}}
            depth, j = 1, i + 1
            while j < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                j += 1
            if depth:
                raise TemplateError(f"Unclosed '{{' in the pattern {text!r} (write '{{{{' for a literal brace)")
            name, _, regex = text[i + 1 : j - 1].partition(":")
            if not _FIELD_NAME.fullmatch(name):
                raise TemplateError(f"Invalid field name {name!r} in the pattern {text!r}")
            if regex:
                try:
                    re.compile(regex)
                except re.error as e:
                    raise TemplateError(f"Invalid regular expression {regex!r} in the pattern {text!r}: {e}") from e
            if literal:
                tokens.append(("literal", literal))
                literal = ""
            tokens.append(("field", name, regex or _DEFAULT_FIELD_REGEX))
            i = j
        elif char == "}":
            raise TemplateError(f"Single '}}' in the pattern {text!r} (write '}}}}' for a literal brace)")
        elif char in "*?":
            if literal:
                tokens.append(("literal", literal))
                literal = ""
            tokens.append(("glob", char))
            i += 1
        else:
            literal += char
            i += 1
    if literal:
        tokens.append(("literal", literal))
    return tokens


class Pattern:
    """A compiled file name pattern, see the module documentation for the syntax.

    Parameters
    ----------
    text : str
        The pattern, a path relative to the content directory, with ``/`` as separator.

    Raises
    ------
    TemplateError
        If the pattern is invalid.
    """

    def __init__(self, text: str):
        self.text = text
        self._tokens = _parse(text)
        fields = []
        for token in self._tokens:
            if token[0] == "field" and token[1] not in fields:
                fields.append(token[1])
        self.fields: tuple[str, ...] = tuple(fields)

    def __repr__(self):
        return f"Pattern({self.text!r})"

    def regex(self, bound: dict | None = None) -> re.Pattern:
        """Return the regular expression of the pattern, the ``bound`` fields being replaced by their value."""
        bound = {k: str(v) for k, v in (bound or {}).items() if k in self.fields}
        return _compile(tuple(self._tokens), tuple(sorted(bound.items())))

    def match(self, path: str, bound: dict | None = None) -> dict[str, str] | None:
        """Match a relative path (``/`` separators).

        Parameters
        ----------
        path : str
            The path to match, relative to the content directory.
        bound : dict or None
            Values imposed to some fields (the variables already set by the template).

        Returns
        -------
        dict or None
            The values of the fields (including the bound ones), or None if the path does not match.
        """
        match = self.regex(bound).fullmatch(path)
        if match is None:
            return None
        values = {k: str(v) for k, v in (bound or {}).items() if k in self.fields}
        values.update(match.groupdict())
        return {name: values[name] for name in self.fields}

    def format_partial(self, values: dict) -> str:
        """Return the pattern with the known fields replaced by their value (for the messages)."""
        parts = []
        for token in self._tokens:
            if token[0] == "field":
                name = token[1]
                parts.append(str(values[name]) if name in values else "{" + name + "}")
            else:
                parts.append(token[1].replace("{", "{{").replace("}", "}}") if token[0] == "literal" else token[1])
        return "".join(parts)

    def format(self, values: dict) -> str:
        """Build a path from the values of all the fields (the globs are not allowed)."""
        parts = []
        for token in self._tokens:
            if token[0] == "literal":
                parts.append(token[1])
            elif token[0] == "field":
                parts.append(str(values[token[1]]))
            else:
                raise TemplateError(f"Cannot build a path from the pattern {self.text!r}: it contains a glob")
        return "".join(parts)


@cache
def _compile(tokens: tuple, bound: tuple) -> re.Pattern:
    bound = dict(bound)
    seen = set()
    regex = ""
    for token in tokens:
        if token[0] == "literal":
            regex += re.escape(token[1])
        elif token[0] == "glob":
            regex += "[^/]*" if token[1] == "*" else "[^/]"
        else:
            name, field_regex = token[1], token[2]
            if name in bound:
                regex += re.escape(bound[name])
            elif name in seen:
                regex += f"(?P={name})"
            else:
                regex += f"(?P<{name}>{field_regex})"
                seen.add(name)
    return re.compile(regex)
