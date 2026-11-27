import gc
import json
import os
import zipfile
from pathlib import Path

import pytest
from snapcheck.snap import Element, ImageElement, load_snap
from snapcheck.snap.elements import FileElement
from snapcheck.snap.rating import Rating
from snapcheck.snap.snap import new_infered_snap
from snapcheck.template import (
    BoardTemplate,
    ElementTemplate,
    SnapTemplate,
    Source,
    TemplateError,
    load_template,
    save_template,
)
from snapcheck.template.cli import main as cli_main

SUBJECTS = ("sub01", "sub02")
VIEWS = ("axial", "coro", "dwi")


@pytest.fixture
def root(tmp_path):
    """sub01_axial.png, sub01_coro.png, sub01_dwi.png, sub02_axial.png..."""
    content = tmp_path / "content"
    content.mkdir()
    for sub in SUBJECTS:
        for view in VIEWS:
            (content / f"{sub}_{view}.png").write_bytes(f"{sub} {view}".encode())
    return content


def srcs(snap):
    return [Path(e.src).name for e in snap.get_all_elements() if isinstance(e, FileElement)]


class TestUseCases:
    def test_snap_per_subject(self, root):
        template = SnapTemplate(
            id="struct",
            title="QC {sub}",
            group_by="sub",
            boards=[
                BoardTemplate(
                    title="Anat",
                    elements=[
                        ElementTemplate(ImageElement(title="Axial {sub}"), source="{sub}_axial.png"),
                        ElementTemplate(ImageElement(title="Coronal"), source="{sub}_coro.png"),
                    ],
                ),
                BoardTemplate(title="DWI", elements=[ElementTemplate(source="{sub}_dwi.png")]),
            ],
        )
        snaps = template.instantiate(root)
        assert [s.title for s in snaps] == ["QC sub01", "QC sub02"]
        assert [b.title for b in snaps[0].boards] == ["Anat", "DWI"]
        assert srcs(snaps[1]) == ["sub02_axial.png", "sub02_coro.png", "sub02_dwi.png"]
        assert snaps[0].boards[0].elements[0].title == "Axial sub01"
        # The paths stay the original ones until the snap is saved
        assert snaps[0].boards[0].elements[0].src == str(root / "sub01_axial.png")
        assert snaps[0].metadata["template"] == {
            "id": "struct",
            "version": "1.0",
            "filename": "sub01.snpk",
            "variables": {"sub": "sub01"},
        }

    def test_default_group_by(self, root):
        """Without group_by, the fields that are not repeated create the snaps."""
        template = SnapTemplate(
            boards=[
                BoardTemplate(elements=[ElementTemplate(source="{sub}_axial.png")]),
                BoardTemplate(elements=[ElementTemplate(source="{sub}_dwi.png")]),
            ]
        )
        assert [srcs(s) for s in template.instantiate(root)] == [
            ["sub01_axial.png", "sub01_dwi.png"],
            ["sub02_axial.png", "sub02_dwi.png"],
        ]

    def test_board_per_subject(self, root):
        rating = Rating(id="dwi_{sub}", name="DWI {sub}")
        template = SnapTemplate(
            title="DWI",
            boards=[
                BoardTemplate(
                    title="{sub}",
                    repeat_by="sub",
                    elements=[ElementTemplate(ImageElement(intended_ratings=[rating]), source="{sub}_dwi.png")],
                )
            ],
        )
        (snap,) = template.instantiate(root)
        assert [b.title for b in snap.boards] == ["sub01", "sub02"]
        assert srcs(snap) == ["sub01_dwi.png", "sub02_dwi.png"]
        assert [(r.id, r.name) for r in snap.ratings] == [("dwi_sub01", "DWI sub01"), ("dwi_sub02", "DWI sub02")]
        assert snap.boards[1].elements[0].intended_ratings[0] is snap.ratings[1]
        # The template is not modified
        assert rating.id == "dwi_{sub}"

    def test_repeated_element_per_view_board(self, root):
        def view_board(view):
            return BoardTemplate(
                title=view,
                elements=[
                    ElementTemplate(
                        Element(title="{sub}"),
                        repeat_by="sub",
                        content=["<b>{sub}</b>", ElementTemplate(source=f"{{sub}}_{view}.png")],
                    )
                ],
            )

        (snap,) = SnapTemplate(boards=[view_board(v) for v in VIEWS]).instantiate(root)
        assert [b.title for b in snap.boards] == list(VIEWS)
        containers = snap.boards[2].elements
        assert [c.title for c in containers] == ["sub01", "sub02"]
        assert containers[1].content[0] == "<b>sub02</b>"
        assert Path(containers[1].content[1].src).name == "sub02_dwi.png"

    def test_snap_per_file(self, root):
        template = SnapTemplate(
            title="{sub}", boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}_coro.png")])]
        )
        snaps = template.instantiate(root)
        assert [srcs(s) for s in snaps] == [["sub01_coro.png"], ["sub02_coro.png"]]

    def test_single_snap(self, root):
        template = SnapTemplate(
            group_by=[], boards=[BoardTemplate(title="{view}", repeat_by=["view"], elements=[
                ElementTemplate(Element(), repeat_by="sub", content=[ElementTemplate(source="{sub}_{view}.png")])
            ])]
        )  # fmt: skip
        (snap,) = template.instantiate(root)
        assert [b.title for b in snap.boards] == ["axial", "coro", "dwi"]
        assert len(snap.get_all_elements()) == 12


class TestBinding:
    def test_variables_restrict_the_files(self, root):
        template = SnapTemplate(boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}_{view}.png")])])
        snaps = template.instantiate(root, {"view": "dwi"})
        assert [srcs(s) for s in snaps] == [["sub01_dwi.png"], ["sub02_dwi.png"]]
        snaps = template.instantiate(root, {"view": "dwi", "sub": "sub02"})
        assert [srcs(s) for s in snaps] == [["sub02_dwi.png"]]

    def test_default_variables(self, root):
        template = SnapTemplate(
            title="{study} {sub}",
            variables={"study": "X"},
            boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}_dwi.png")])],
        )
        assert template.instantiate(root)[0].title == "X sub01"
        assert template.instantiate(root, {"study": "Y"})[0].title == "Y sub01"

    def test_join_of_sources_with_different_fields(self, root):
        (root / "ref.png").write_bytes(b"ref")
        template = SnapTemplate(
            boards=[
                BoardTemplate(
                    elements=[ElementTemplate(source="ref.png"), ElementTemplate(source="{sub}_{view}.png")],
                )
            ]
        )
        snaps = template.instantiate(root)
        assert len(snaps) == 6
        assert srcs(snaps[0]) == ["ref.png", "sub01_axial.png"]

    def test_natural_order(self, tmp_path):
        for i in (10, 2, 1):
            (tmp_path / f"s{i}.png").write_bytes(b"")
        template = SnapTemplate(
            group_by=[], boards=[BoardTemplate(repeat_by="i", elements=[ElementTemplate(source="s{i}.png")])]
        )
        assert srcs(template.instantiate(tmp_path)[0]) == ["s1.png", "s2.png", "s10.png"]

    def test_subdirectories(self, tmp_path):
        for sub in SUBJECTS:
            (tmp_path / sub / "anat").mkdir(parents=True)
            (tmp_path / sub / "anat" / f"{sub}_T1w.png").write_bytes(b"")
        (tmp_path / "sub03" / "anat").mkdir(parents=True)
        (tmp_path / "sub03" / "anat" / "other_T1w.png").write_bytes(b"")
        template = SnapTemplate(boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}/anat/{sub}_T1w.png")])])
        assert [srcs(s) for s in template.instantiate(tmp_path)] == [["sub01_T1w.png"], ["sub02_T1w.png"]]

    def test_unknown_repeat_variable(self, root):
        template = SnapTemplate(boards=[BoardTemplate(repeat_by="run", elements=[ElementTemplate(source="{sub}.png")])])
        with pytest.raises(TemplateError, match="run are in no pattern"):
            template.instantiate(root)


class TestProblems:
    def test_missing_file(self, root):
        os.remove(root / "sub02_dwi.png")
        template = SnapTemplate(
            group_by="sub",
            boards=[
                BoardTemplate(
                    title="B",
                    elements=[ElementTemplate(source="{sub}_axial.png"), ElementTemplate(source="{sub}_dwi.png")],
                )
            ],
        )
        with pytest.raises(TemplateError, match="no file matches 'sub02_dwi.png'") as error:
            template.instantiate(root)
        assert len(error.value.problems) == 1

        with pytest.warns(UserWarning, match="sub02_dwi.png"):
            snaps = template.instantiate(root, strict=False)
        assert srcs(snaps[1]) == ["sub02_axial.png"]

        report = template.match(root)
        assert not report.ok
        assert "sub02_dwi.png" in report.problems[0]

    def test_optional_file(self, root):
        os.remove(root / "sub02_dwi.png")
        template = SnapTemplate(
            group_by="sub",
            boards=[
                BoardTemplate(
                    elements=[
                        ElementTemplate(source="{sub}_axial.png"),
                        ElementTemplate(source=Source(pattern="{sub}_dwi.png", optional=True)),
                    ]
                )
            ],
        )
        assert [srcs(s) for s in template.instantiate(root)] == [
            ["sub01_axial.png", "sub01_dwi.png"],
            ["sub02_axial.png"],
        ]

    def test_ambiguous_file(self, root):
        template = SnapTemplate(group_by=[], boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}_dwi.png")])])
        with pytest.raises(TemplateError, match="2 files match.*add sub to a repeat_by"):
            template.instantiate(root)
        template = SnapTemplate(boards=[BoardTemplate(elements=[ElementTemplate(source="*_dwi.png")])])
        with pytest.raises(TemplateError, match="make the pattern stricter"):
            template.instantiate(root)

    def test_no_file(self, tmp_path):
        template = SnapTemplate(boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}.png")])])
        with pytest.raises(TemplateError, match="no file of"):
            template.instantiate(tmp_path)

    def test_unknown_variable(self, root):
        template = SnapTemplate(
            title="{subject}", boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}_dwi.png")])]
        )
        with pytest.raises(TemplateError, match="unknown variable 'subject'.*Available variables: sub"):
            template.instantiate(root)

    def test_invalid_elements(self):
        with pytest.raises(TemplateError, match="must be a FileElement"):
            ElementTemplate(Element(), source="a.png")
        with pytest.raises(TemplateError, match="can have a content"):
            ElementTemplate(ImageElement(), content=["text"])


class TestReport:
    def test_dry_run(self, root):
        calls = []

        def render(ctx):
            calls.append(ctx.path)

        template = SnapTemplate(
            boards=[BoardTemplate(elements=[ElementTemplate(source=Source(pattern="{sub}_dwi.png", render=render))])]
        )
        report = template.match(root)
        assert report.ok and not calls
        assert [s.filename for s in report.snaps] == ["sub01.snpk", "sub02.snpk"]
        assert report.snaps[0].files == ["sub01_dwi.png"]
        assert "2 snap(s)" in str(report)

    def test_unused_files(self, root):
        template = SnapTemplate(boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}_dwi.png")])])
        assert template.match(root).unused == []
        # Ambiguous files are not used
        template = SnapTemplate(
            group_by="sub",
            boards=[
                BoardTemplate(
                    elements=[ElementTemplate(source="{sub}_axial.png"), ElementTemplate(source="{sub}_{view}.png")]
                )
            ],
        )
        report = template.match(root, {"sub": "sub01"})
        assert len(report.problems) == 1
        assert report.unused == ["sub01_coro.png", "sub01_dwi.png"]

    def test_shared_rating_warning(self, root):
        template = SnapTemplate(
            group_by=[],
            boards=[
                BoardTemplate(
                    repeat_by="sub",
                    elements=[
                        ElementTemplate(ImageElement(intended_ratings=[Rating(name="DWI")]), source="{sub}_dwi.png")
                    ],
                )
            ],
        )
        report = template.match(root)
        assert "shared by all the repetitions" in report.warnings[0]
        (snap,) = template.instantiate(root)
        assert [r.id for r in snap.ratings] == ["dwi"]


class TestNames:
    def test_filename(self, root):
        template = SnapTemplate(
            filename="qc_{sub}", boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}_dwi.png")])]
        )
        assert [s.metadata["template"]["filename"] for s in template.instantiate(root)] == [
            "qc_sub01.snpk",
            "qc_sub02.snpk",
        ]
        template.filename = "same"
        assert [s.metadata["template"]["filename"] for s in template.instantiate(root)] == ["same.snpk", "same_1.snpk"]

    def test_metadata_and_ratings(self, root):
        template = SnapTemplate(
            metadata={"subject": "{sub}", "nested": {"list": ["{sub}", 1]}},
            ratings=[Rating(id="global_{sub}", name="Global", description="Quality of {sub}", value=2)],
            boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}_dwi.png")])],
        )
        snap = template.instantiate(root)[0]
        assert snap.metadata["subject"] == "sub01"
        assert snap.metadata["nested"] == {"list": ["sub01", 1]}
        assert snap.ratings[0].id == "global_sub01"
        assert snap.ratings[0].description == "Quality of sub01"
        # The answers are reset
        assert snap.ratings[0].value is None

    def test_literal_braces(self, root):
        template = SnapTemplate(
            title="{{x}} {sub}", boards=[BoardTemplate(elements=[ElementTemplate(source="{sub}_dwi.png")])]
        )
        assert template.instantiate(root)[0].title == "{x} sub01"


class TestHooks:
    def test_on_match_variables(self, root):
        def view_info(ctx):
            return {
                "view_name": ctx.variables["view"].upper(),
                "subject_age": {"sub01": 30, "sub02": 40}[ctx.variables["sub"]],
            }

        source = Source(pattern="{sub}_{view}.png", on_match=view_info)
        template = SnapTemplate(
            title="{sub} ({subject_age} y)",
            boards=[
                BoardTemplate(
                    title="{subject_age:.1f}",
                    elements=[ElementTemplate(ImageElement(title="{view_name}"), repeat_by="view", source=source)],
                )
            ],
        )
        snap = template.instantiate(root)[1]
        # The variables of the elements are available in the board and the snap when they are common
        assert snap.title == "sub02 (40 y)"
        assert snap.boards[0].title == "40.0"
        assert [e.title for e in snap.boards[0].elements] == ["AXIAL", "CORO", "DWI"]

        # Different values in the board: not available
        template.boards[0].title = "{view_name}"
        with pytest.raises(TemplateError, match="unknown variable 'view_name'"):
            template.instantiate(root)

    def test_json_sidecar(self, tmp_path):
        (tmp_path / "sub01_dwi.nii.gz").write_bytes(b"")
        (tmp_path / "sub01_dwi.json").write_text(json.dumps({"EchoTime": 0.09}))
        (tmp_path / "sub02_dwi.nii.gz").write_bytes(b"")
        source = Source(pattern="{sub}_dwi.nii.gz", on_match="snapcheck.template.hooks:json_sidecar")
        template = SnapTemplate(
            boards=[BoardTemplate(elements=[ElementTemplate(FileElement(title="TE={EchoTime}"), source=source)])]
        )
        with pytest.raises(TemplateError, match="unknown variable 'EchoTime'"):
            template.instantiate(tmp_path)
        snap = template.instantiate(tmp_path, {"sub": "sub01"})[0]
        assert snap.boards[0].elements[0].title == "TE=0.09"

    def test_render(self, root, tmp_path):
        calls = []

        def screenshots(ctx):
            calls.append(ctx.relpath)
            assert ctx.variables["sub"] in ctx.relpath
            outputs = {}
            for view in ("ax", "co"):
                outputs[view] = ctx.output(f"_{view}.png")
                outputs[view].write_text(f"{ctx.relpath} {view}")
            return outputs

        def source(view):
            return Source(pattern="{sub}_dwi.png", render=screenshots, output=view)

        template = SnapTemplate(
            boards=[
                BoardTemplate(elements=[ElementTemplate(source=source("ax")), ElementTemplate(source=source("co"))])
            ]
        )
        work_dir = tmp_path / "work"
        snaps = template.instantiate(root, work_dir=str(work_dir))
        # Called once per file
        assert calls == ["sub01_dwi.png", "sub02_dwi.png"]
        assert snaps[0].boards[0].elements[1].src == str(work_dir / "sub01_dwi_co.png")

        # The rendered files are copied when saving
        snaps[0].save(str(tmp_path / "s.snpk"))
        loaded = load_snap(str(tmp_path / "s.snpk"))
        element = loaded.boards[0].elements[1]
        assert element.is_local
        assert (Path(loaded._dir.name) / element.src).read_text() == "sub01_dwi.png co"
        loaded.close()

    @pytest.mark.parametrize(
        ("render", "output", "message"),
        [
            (lambda ctx: {"a": "x.png"}, None, "choose one with the output"),
            (lambda ctx: {"a": "x.png"}, "b", "created no 'b' file"),
            (lambda ctx: "/does/not/exist.png", None, "did not create a file"),
        ],
    )
    def test_render_errors(self, root, render, output, message):
        source = Source(pattern="{sub}_dwi.png", render=render, output=output)
        template = SnapTemplate(boards=[BoardTemplate(elements=[ElementTemplate(source=source)])])
        with pytest.raises(TemplateError, match=message):
            template.instantiate(root)

    def test_temporary_work_dir_lives_with_the_snaps(self, root):
        def render(ctx):
            path = ctx.output(".txt")
            path.write_text("x")
            return path

        template = SnapTemplate(
            boards=[
                BoardTemplate(
                    elements=[ElementTemplate(FileElement(), source=Source(pattern="{sub}_dwi.png", render=render))]
                )
            ]
        )
        snaps = template.instantiate(root)
        gc.collect()
        assert Path(snaps[0].boards[0].elements[0].src).is_file()

    def test_invalid_reference(self):
        with pytest.raises(TemplateError, match="Invalid hook reference"):
            Source(pattern="a.png", on_match="no_colon")
        template = SnapTemplate(
            boards=[
                BoardTemplate(elements=[ElementTemplate(source=Source(pattern="a.png", on_match="snapcheck:missing"))])
            ]
        )
        with pytest.raises(TemplateError, match="Cannot resolve the hook"):
            template.match(".")


HOOKS_PY = """
def sidecar_te(ctx):
    return {"label": ctx.stem.upper()}
"""


class TestTemplateFiles:
    @pytest.fixture
    def hooks_dir(self, tmp_path):
        hooks = tmp_path / "templates"
        hooks.mkdir()
        (hooks / "my_hooks.py").write_text(HOOKS_PY)
        return hooks

    def test_file_hook_reference(self, root, hooks_dir):
        source = Source(pattern="{sub}_dwi.png", on_match="my_hooks.py:sidecar_te")
        template = SnapTemplate(title="{label}", boards=[BoardTemplate(elements=[ElementTemplate(source=source)])])
        template._base_dir = str(hooks_dir)
        assert template.instantiate(root)[0].title == "SUB01_DWI"

    def test_save_and_load(self, root, hooks_dir, tmp_path):
        logo = tmp_path / "logo.png"
        logo.write_bytes(b"logo")
        rating = Rating(id="q_{sub}", name="Quality")
        template = SnapTemplate(
            id="qc",
            version="2.0",
            title="{label}",
            boards=[
                BoardTemplate(
                    title="B",
                    elements=[
                        ImageElement(title="logo", src=str(logo)),
                        ElementTemplate(
                            ImageElement(intended_ratings=[rating]),
                            source=Source(
                                pattern="{sub}_dwi.png", on_match=str(hooks_dir / "my_hooks.py") + ":sidecar_te"
                            ),
                        ),
                        ElementTemplate(ImageElement(intended_ratings=[rating]), source="{sub}_axial.png"),
                    ],
                )
            ],
        )
        path = hooks_dir / "qc.snpt"
        save_template(template, str(path))
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            data = json.loads(archive.read("template.json"))
        assert sorted(names) == ["content/logo.png", "template.json"]
        # No code, only references, relative to the template file
        assert "my_hooks.py:sidecar_te" in json.dumps(data)
        assert str(hooks_dir) not in json.dumps(data)
        # The template is not modified
        assert template.boards[0].elements[0].src == str(logo)

        loaded = load_template(str(path))
        assert (loaded.id, loaded.version) == ("qc", "2.0")
        snap = loaded.instantiate(root)[0]
        assert snap.title == "SUB01_DWI"
        assert Path(snap.boards[0].elements[0].src).read_bytes() == b"logo"
        # The rating shared by two elements is still shared
        assert [r.id for r in snap.ratings] == ["q_sub01"]

    def test_save_script_hook(self, tmp_path):
        source = Source(pattern="a.png", render=lambda ctx: None)
        template = SnapTemplate(boards=[BoardTemplate(elements=[ElementTemplate(source=source)])])
        with pytest.raises(TemplateError, match="cannot be saved"):
            save_template(template, str(tmp_path / "t.snpt"))

    def test_load_python_file(self, root, hooks_dir):
        (hooks_dir / "qc_template.py").write_text(
            "from snapcheck.template import *\n"
            "def label(ctx):\n    return {'label': ctx.variables['sub'] + '!'}\n"
            "template = SnapTemplate(title='{label}', boards=[BoardTemplate(elements=["
            "ElementTemplate(source=Source(pattern='{sub}_dwi.png', on_match=label))])])\n"
        )
        template = load_template(str(hooks_dir / "qc_template.py"))
        assert template.instantiate(root)[0].title == "sub01!"
        # The hooks of the python file are referred to by its path
        path = hooks_dir / "qc.snpt"
        template.save(str(path))
        assert load_template(str(path)).instantiate(root)[1].title == "sub02!"

    def test_invalid_files(self, tmp_path):
        with pytest.raises(TemplateError, match="does not exist"):
            load_template(str(tmp_path / "none.snpt"))
        (tmp_path / "bad.snpt").write_text("not a zip")
        with pytest.raises(TemplateError, match="not a valid template"):
            load_template(str(tmp_path / "bad.snpt"))
        (tmp_path / "empty.py").write_text("x = 1\n")
        with pytest.raises(TemplateError, match="no SnapTemplate"):
            load_template(str(tmp_path / "empty.py"))


class TestDefaults:
    def test_infered_snap_from_image(self, root):
        snap = new_infered_snap(str(root / "sub01_axial.png"))
        assert snap.title == "Untitled Snap"
        assert [b.title for b in snap.boards] == ["Board 1"]
        assert srcs(snap) == ["sub01_axial.png"]

    def test_infered_snap_from_directory(self, root):
        (root / "notes.txt").write_text("")
        snap = load_snap(str(root))
        assert snap.title == "content"
        assert [b.title for b in snap.boards] == [f"{s}_{v}" for s in SUBJECTS for v in VIEWS]

    def test_unsupported(self, tmp_path):
        (tmp_path / "a.txt").write_text("")
        with pytest.raises(OSError, match="not supported"):
            new_infered_snap(str(tmp_path / "a.txt"))
        with pytest.raises(OSError, match="Cannot create a snap"):
            new_infered_snap(str(tmp_path))

    def test_relative_src_is_made_absolute(self, root, monkeypatch):
        monkeypatch.chdir(root)
        assert ImageElement(src="sub01_dwi.png").src == str(root / "sub01_dwi.png")
        assert ImageElement(src="").src == ""
        assert ImageElement(src="rel.png", is_local=True).src == "rel.png"
