"""Built-in templates, used to open images directly in the application."""

from snapcheck.snap.elements import ImageElement
from snapcheck.template.model import BoardTemplate, ElementTemplate, SnapTemplate

IMAGE_EXTENSIONS = ("jpg", "jpeg", "png", "gif", "bmp", "tif", "tiff", "svg", "webp")
"""Extensions of the images displayed by the built-in templates."""

_IMAGE_PATTERN = "{name}.{ext:(?i:" + "|".join(IMAGE_EXTENSIONS) + ")}"


def single_image_template() -> SnapTemplate:
    """A snap per image of a directory, with a single board."""
    return SnapTemplate(
        id="snapcheck.single_image",
        title="Untitled Snap",
        filename="{name}.snpk",
        boards=[BoardTemplate(title="Board 1", elements=[ElementTemplate(ImageElement(), source=_IMAGE_PATTERN)])],
    )


def image_directory_template() -> SnapTemplate:
    """A single snap for all the images of a directory, with a board per image.

    The title of the snap is the variable ``folder`` (``"Untitled Snap"`` by default).
    """
    return SnapTemplate(
        id="snapcheck.image_directory",
        title="{folder}",
        filename="{folder}.snpk",
        group_by=[],
        variables={"folder": "Untitled Snap"},
        boards=[
            BoardTemplate(
                title="{name}",
                repeat_by=["name", "ext"],
                elements=[ElementTemplate(ImageElement(title="{name}"), source=_IMAGE_PATTERN)],
            )
        ],
    )
