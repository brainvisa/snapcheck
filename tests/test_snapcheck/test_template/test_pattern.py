import pytest
from snapcheck.template import Pattern, TemplateError


class TestPattern:
    def test_fields(self):
        assert Pattern("{sub}_{view}.png").fields == ("sub", "view")
        assert Pattern("{sub}/{sub}_T1w.nii.gz").fields == ("sub",)
        assert Pattern("static.png").fields == ()

    def test_match(self):
        pattern = Pattern("{sub}_{view}.png")
        assert pattern.match("sub01_axial.png") == {"sub": "sub01", "view": "axial"}
        assert pattern.match("sub01_axial.jpg") is None
        # A field does not match the directory separator
        assert pattern.match("dir/sub01_axial.png") is None

    def test_match_bound(self):
        pattern = Pattern("{sub}_{view}.png")
        assert pattern.match("sub_01_axial.png", {"sub": "sub_01"}) == {"sub": "sub_01", "view": "axial"}
        assert pattern.match("sub01_axial.png", {"sub": "sub02"}) is None
        # The variables that are not fields of the pattern are ignored
        assert pattern.match("sub01_axial.png", {"other": 1}) == {"sub": "sub01", "view": "axial"}

    def test_bound_value_is_literal(self):
        assert Pattern("{name}.png").match("a.b.png", {"name": "a.b"}) == {"name": "a.b"}
        assert Pattern("{name}.png").match("axb.png", {"name": "a.b"}) is None

    def test_custom_regex(self):
        pattern = Pattern(r"{sub:sub\d{2}}_{run:\d+}.png")
        assert pattern.match("sub01_3.png") == {"sub": "sub01", "run": "3"}
        assert pattern.match("subAB_3.png") is None

    def test_repeated_field(self):
        pattern = Pattern("{sub}/anat/{sub}_T1w.nii.gz")
        assert pattern.match("sub01/anat/sub01_T1w.nii.gz") == {"sub": "sub01"}
        assert pattern.match("sub01/anat/sub02_T1w.nii.gz") is None

    def test_globs_and_braces(self):
        assert Pattern("*_axial.png").match("sub01_axial.png") == {}
        assert Pattern("img?.png").match("img1.png") == {}
        assert Pattern("img?.png").match("img10.png") is None
        assert Pattern("{{x}}_{sub}.png").match("{x}_s1.png") == {"sub": "s1"}

    def test_format(self):
        assert Pattern("{sub}_{view}.png").format({"sub": "s1", "view": "ax"}) == "s1_ax.png"
        assert Pattern("{sub}_{view}.png").format_partial({"sub": "s1"}) == "s1_{view}.png"
        with pytest.raises(TemplateError, match="glob"):
            Pattern("*.png").format({})

    @pytest.mark.parametrize("text", ["{sub", "sub}", "{1sub}", "{sub:(}"])
    def test_invalid(self, text):
        with pytest.raises(TemplateError):
            Pattern(text)
