"""
.. _example_snap_template:

=============================
Create snaps from a template
=============================

A template describes the boards, the elements and the ratings of the snaps once, and is applied to
a directory of figures: here, a snap per subject, from the views produced by a processing pipeline.
See :ref:`templates` for all the details.
"""

# %%
# The content directory
# ---------------------
# A pipeline usually writes its figures with a naming convention. This example builds such a
# directory from the images of ``test_data``: three views per subject, and a sidecar JSON file
# with information about the acquisition.

import json
import shutil
import tempfile
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.image import imread
from snapcheck.snap import Element, ImageElement
from snapcheck.snap.rating import Rating, RatingScale, RatingScaleItem
from snapcheck.template import BoardTemplate, ElementTemplate, SnapTemplate, Source, load_template

try:
    DATA_DIR = Path(__file__).parent / "test_data"
except NameError:  # The documentation build runs the examples from their directory
    DATA_DIR = Path("test_data")

root = Path(tempfile.mkdtemp()) / "qc"
root.mkdir()
for sub, age in (("sub01", 31), ("sub02", 45)):
    shutil.copy(DATA_DIR / "mni_axial.png", root / f"{sub}_axial.png")
    shutil.copy(DATA_DIR / "mni_coronal.png", root / f"{sub}_coro.png")
    shutil.copy(DATA_DIR / "mni_lightbox.png", root / f"{sub}_dwi.png")
    (root / f"{sub}_dwi.json").write_text(json.dumps({"age": age, "EchoTime": 0.089}))

print(*sorted(p.name for p in root.iterdir()), sep="\n")

# %%
# The ratings
# -----------
# The ratings are defined like for a snap. Their ``id``, ``name`` and ``description`` can contain
# variables: they are replaced in each snap.

scale = RatingScale(
    description="Quality",
    ratings=[
        RatingScaleItem(name="Bad", value=0, color="#5f3c00"),
        RatingScaleItem(name="Good", value=1, color="#364900"),
    ],
)
anat = Rating(name="Anatomy", description="Quality of the views of {sub}", scale=scale)
dwi = Rating(name="Diffusion", scale=scale)

# %%
# A snap per subject
# ------------------
# The patterns of the sources name the variable parts of the file names: ``{sub}``. Each snap
# displays the files of one subject (``group_by``, here the default: all the fields of the
# patterns). The first board shows two views side by side, the second one the diffusion image
# with the age read from the sidecar file by a hook.


def grayscale(ctx):
    """A ``render`` hook: create the image to display from the matched file."""
    output = ctx.output("_gray.png")
    image = imread(ctx.path)
    plt.imsave(output, image[..., :3].mean(axis=-1), cmap="gray")
    return output


template = SnapTemplate(
    id="example_qc",
    version="1.0",
    title="QC of {sub}",
    description="Age: {age} years",
    metadata={"subject": "{sub}"},
    boards=[
        BoardTemplate(
            title="Anatomy",
            description="Check the contrast of the views.",
            elements=[
                ElementTemplate(
                    Element(title="Views of {sub}", intended_ratings=[anat]),
                    content=[
                        ElementTemplate(ImageElement(title="Axial"), source="{sub}_axial.png"),
                        ElementTemplate(ImageElement(title="Coronal"), source="{sub}_coro.png"),
                    ],
                ),
            ],
        ),
        BoardTemplate(
            title="Diffusion",
            elements=[
                ElementTemplate(
                    ImageElement(title="DWI, TE={EchoTime:.3f} s", intended_ratings=[dwi]),
                    source=Source(
                        pattern="{sub}_dwi.png",
                        on_match="snapcheck.template.hooks:json_sidecar",
                        render=grayscale,
                    ),
                ),
            ],
        ),
    ],
)

# %%
# Check the template first
# ------------------------
# :meth:`~snapcheck.template.SnapTemplate.match` is a dry run: it lists the snaps that would be
# created and the problems (missing or ambiguous files), without creating the files.

print(template.match(root))

# %%
# Create the snaps
# ----------------
# The elements display the original files (or the ones created by the ``render`` hooks) until the
# snaps are saved: they are then copied in the snap files.

output_dir = root.parent / "snaps"
snaps = template.instantiate(root, output_dir=output_dir)
for snap in snaps:
    print(snap._filepath, "-", snap.title, "-", snap.description)
    for board in snap.boards:
        print("   ", board.title, [element.title for element in board.get_all_elements()])
    print("    ratings:", [rating.id for rating in snap.ratings])

# %%
# A board per subject
# -------------------
# The same files can make other snaps: a single snap of the diffusion images (``group_by=[]``),
# with a board per subject (``repeat_by``). The id of the rating contains ``{sub}``: each board has
# its own rating. With a constant id, the rating would be shared by all the boards.

dwi_template = SnapTemplate(
    id="example_dwi",
    title="Diffusion QC",
    group_by=[],
    filename="dwi.snpk",
    boards=[
        BoardTemplate(
            title="{sub}",
            repeat_by="sub",
            elements=[
                ElementTemplate(
                    ImageElement(
                        title="{sub}, {age} years", intended_ratings=[Rating(id="dwi_{sub}", name="DWI {sub}")]
                    ),
                    source=Source(pattern="{sub}_dwi.png", on_match="snapcheck.template.hooks:json_sidecar"),
                )
            ],
        )
    ],
)
(dwi_snap,) = dwi_template.instantiate(root)
print([board.title for board in dwi_snap.boards], [rating.id for rating in dwi_snap.ratings])

# %%
# Save the template
# -----------------
# A template file (``.snpt``) never contains python code: the hooks are saved as references
# (``"module:function"`` or ``"file.py:function"``). ``grayscale`` is defined in this script, so
# the first template cannot be saved; the second one only refers to a hook of snapcheck.

template_file = root.parent / "dwi.snpt"
dwi_template.save(template_file)
print(load_template(template_file).match(root))

# %%
# The template can then be applied from the command line:
#
# .. code-block:: shell
#
#    snapcheck-create dwi.snpt /data/qc -o snaps/
