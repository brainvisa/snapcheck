.. _templates:

=========
Templates
=========

A **template** (:class:`~snapcheck.template.SnapTemplate`) is a model of snap: the boards, the
elements and the ratings to create, without their files. It is applied to a **content directory**,
the figures produced by a pipeline for example, to create the snaps:

.. code-block:: python

   from snapcheck.template import BoardTemplate, ElementTemplate, SnapTemplate

   template = SnapTemplate(
       title="QC of {sub}",
       boards=[
           BoardTemplate(title="Anatomy", elements=[
               ElementTemplate(source="{sub}_axial.png"),
               ElementTemplate(source="{sub}_coro.png"),
           ]),
           BoardTemplate(title="Diffusion", elements=[ElementTemplate(source="{sub}_dwi.png")]),
       ],
   )
   print(template.match("/data/qc"))                         # dry run: what would be created
   template.instantiate("/data/qc", output_dir="snaps/")     # sub01.snpk, sub02.snpk...

The same template creates the same ratings in all the snaps, so the ratings of a whole study can be
compared. The snaps keep the id and the version of their template, and the values of its variables,
in ``snap.metadata["template"]``.

The :ref:`template example <example_snap_template>` shows a complete use case.


Patterns and variables
======================

Each element displaying a file has a **source** (:class:`~snapcheck.template.Source`). Its
**pattern** is the path of the file relative to the content directory, where the variable parts are
named **fields** (:class:`~snapcheck.template.Pattern`):

============================== =================================================================
Pattern                        Matches
============================== =================================================================
``{sub}_axial.png``            ``sub01_axial.png`` with ``sub = "sub01"``
``{sub}_{view}.png``           ``sub01_coro.png`` with ``sub = "sub01"`` and ``view = "coro"``
``{sub}/anat/{sub}_T1w.png``   a field used twice must have the same value
``{sub:sub\d+}_{run:\d{2}}``   a field with its own regular expression
``*_axial.png``                ``*`` (any characters) and ``?`` (one character) are not named
``{{literal}}_{sub}.png``      ``{{`` and ``}}`` are literal braces
============================== =================================================================

A field without its own regular expression matches at least one character but never ``/``: the
sub-directories are written in the pattern. Only the directory levels used by the patterns are scanned.

The fields become **variables**. Each level of the template (the snap, the boards, the elements)
can **set** variables, which are then replaced by their value in the patterns of the levels below
it. Once all the levels have set their variables, the pattern of each source must match **exactly
one file**.

Three parameters set the variables:

.. list-table::
   :header-rows: 1
   :widths: 35 65

   * - Parameter
     - Effect
   * - :class:`SnapTemplate.group_by <snapcheck.template.SnapTemplate>`
     - the variables that are the same for all the files of a snap: a snap is created per value
   * - :class:`BoardTemplate.repeat_by <snapcheck.template.BoardTemplate>`
     - a board is created per value, among the files of the snap
   * - :class:`ElementTemplate.repeat_by <snapcheck.template.ElementTemplate>`
     - an element is created per value, among the files of the board (or of the enclosing element)

By default (``group_by=None``), the snaps are grouped by **all the fields of the patterns that are
not used by a** ``repeat_by``: a template with a single source creates a snap per file, and the
fields that are left to the snaps can never be ambiguous. ``group_by=[]`` creates a single snap.

The values of a variable are the ones found in the files of the sources of the level (including the
sources of its content), sorted in the natural order (``sub2`` before ``sub10``). With several
variables, the values found by the sources that have the same variables are put together, and the
sources with different variables are combined: a source without the variable (ex: a reference
image ``ref.png``) is displayed in each repetition.

The variables given to :meth:`~snapcheck.template.SnapTemplate.instantiate` (or set in
:attr:`SnapTemplate.variables <snapcheck.template.SnapTemplate>`, the defaults) are set first:
they **restrict the files** matched by the patterns that use them.

.. code-block:: python

   template.instantiate("/data/qc", {"sub": "sub01"})   # only the snap of sub01


Four templates for the same files
---------------------------------

With these files::

   sub01_axial.png   sub01_coro.png   sub01_dwi.png
   sub02_axial.png   sub02_coro.png   sub02_dwi.png

**A snap per subject**, with the axial and coronal views on the first board and the diffusion image
on the second one: ``sub`` is the only field and is not repeated, so the default ``group_by`` is
``["sub"]``.

.. code-block:: python

   SnapTemplate(title="QC {sub}", boards=[
       BoardTemplate(title="Anatomy", elements=[
           ElementTemplate(ImageElement(title="Axial"), source="{sub}_axial.png"),
           ElementTemplate(ImageElement(title="Coronal"), source="{sub}_coro.png"),
       ]),
       BoardTemplate(title="Diffusion", elements=[ElementTemplate(source="{sub}_dwi.png")]),
   ])
   # -> sub01.snpk, sub02.snpk

**A single snap of the diffusion images, with a board per subject**: ``sub`` is repeated by the
board, there is nothing left to group the snaps by.

.. code-block:: python

   SnapTemplate(title="Diffusion", filename="dwi.snpk", boards=[
       BoardTemplate(title="{sub}", repeat_by="sub", elements=[
           ElementTemplate(ImageElement(intended_ratings=[Rating(id="dwi_{sub}", name="DWI {sub}")]),
                           source="{sub}_dwi.png"),
       ]),
   ])
   # -> dwi.snpk: boards sub01, sub02

**A single snap with a board per view, each one repeating an element per subject**: the repeated
element is a container (:class:`~snapcheck.snap.elements.Element`) whose content is the image. It
takes the values of ``sub`` from the source of its content, and sets ``sub`` for it.

.. code-block:: python

   def view_board(view, title):
       return BoardTemplate(title=title, elements=[
           ElementTemplate(Element(title="{sub}"), repeat_by="sub", content=[
               ElementTemplate(source=f"{{sub}}_{view}.png"),
           ]),
       ])

   SnapTemplate(boards=[view_board("axial", "Axial"), view_board("coro", "Coronal"),
                        view_board("dwi", "Diffusion")])

**A snap per coronal view**: a single source, so a snap per file.

.. code-block:: python

   SnapTemplate(title="{sub}", boards=[
       BoardTemplate(title="Coronal", elements=[ElementTemplate(source="{sub}_coro.png")]),
   ])


Texts with variables
====================

The texts of the template use the variables with the python ``str.format`` syntax (``{sub}``,
``{EchoTime:.3f}``; write ``{{`` and ``}}`` for literal braces):

- the snap: ``title``, ``description``, ``filename`` and the strings of ``metadata``;
- the boards: ``title`` and ``description``;
- the elements: ``title``, the ``content`` when it is a text (HTML), the ``text`` of the
  annotations;
- the ratings, of the snap and of the elements: ``id``, ``name`` and ``description``.

An unknown variable is an error, which lists the available ones. A level can use its own variables
and the ones of the levels above it. The variables set by the sources of a board (their fields and
the ones returned by the ``on_match`` hooks) are also available in the board, and the ones of the
boards in the snap, **when they have the same value in all the files** (ex: the age of the
subject, read from the sidecar files, in the title of the snap).

The file name of the snaps is :attr:`SnapTemplate.filename <snapcheck.template.SnapTemplate>`, by
default the values of the grouping variables joined with ``_`` (``sub01.snpk``). Two snaps with the
same name get a numeric suffix.


Ratings
-------

The ratings are defined as in a snap: in the ``intended_ratings`` of the elements, and in
:attr:`SnapTemplate.ratings <snapcheck.template.SnapTemplate>` for the ratings that are not
intended by an element. They are copied in each snap, their answers reset, then shared by id (see
:doc:`ratings`). So, in a repeated board or element:

- an id **with a variable** (``"dwi_{sub}"``) creates **a rating per repetition**;
- a **constant** id (``"dwi"``) creates **a single rating, shared** by all the repetitions. It is
  sometimes what you want (a global rating of the board), and often a mistake: the dry run warns
  about it.

The id of a rating is generated from its name when it is not given: ``Rating(name="DWI {sub}")``
has the id ``"dwi_{sub}"``.


Missing and ambiguous files
===========================

A source that matches no file, or several files, is a problem. All the problems are collected,
then :meth:`~snapcheck.template.SnapTemplate.instantiate` raises a
:class:`~snapcheck.template.TemplateError` listing them (``error.problems``). With
``strict=False``, it warns and skips the elements concerned instead.

A source with ``optional=True`` is removed silently when its file is missing:

.. code-block:: python

   ElementTemplate(source=Source(pattern="{sub}_fieldmap.png", optional=True))

Check a template with :meth:`~snapcheck.template.SnapTemplate.match` before applying it: this dry
run returns a :class:`~snapcheck.template.MatchReport` with the snaps that would be created (file
name, title, boards, files used), the problems, the warnings and the **unused files** (matched by a
pattern but displayed by no snap). The ``render`` hooks are not called.

.. code-block:: python

   report = template.match("/data/qc")
   print(report)
   if report.ok:
       template.instantiate("/data/qc", output_dir="snaps/")


Hooks
=====

The hooks are python functions called by a source. They receive a
:class:`~snapcheck.template.MatchContext`: the matched file (``path``, ``relpath``, ``stem``), the
content directory (``root``), the ``variables`` and the directory where to create files
(``work_dir``).

``on_match(ctx) -> dict | None``
   Called once for each matched file, returns variables to use in the template. It must be fast:
   it is also called by the dry run. :func:`~snapcheck.template.json_sidecar`
   (``"snapcheck.template.hooks:json_sidecar"``) returns the values of the sidecar JSON file
   (``sub01_dwi.nii.gz`` -> ``sub01_dwi.json``, BIDS style).

``render(ctx) -> path | dict[str, path]``
   Creates the file to display from the matched file, and returns its path. It is called only for
   the files used by the snaps, once per file. It can return several files in a dict, the elements
   then choose one with :attr:`Source.output <snapcheck.template.Source>`: the image is read only
   once.

For example, to review NIfTI images with the information of their sidecar files:

.. code-block:: python

   # qc_hooks.py
   from nilearn import plotting

   def screenshots(ctx):
       outputs = {}
       for mode in ("x", "z"):
           outputs[mode] = ctx.output(f"_{mode}.png")   # in the work directory, unique per file
           plotting.plot_anat(str(ctx.path), display_mode=mode, output_file=str(outputs[mode]))
       return outputs

.. code-block:: python

   # qc_template.py
   from snapcheck.snap import ImageElement, RowElement
   from snapcheck.template import BoardTemplate, ElementTemplate, SnapTemplate, Source

   def view(mode):
       return ElementTemplate(
           ImageElement(title="{sub}: TR={RepetitionTime} s"),
           source=Source(
               pattern="{sub}/anat/{sub}_T1w.nii.gz",
               on_match="snapcheck.template.hooks:json_sidecar",
               render="qc_hooks.py:screenshots",
               output=mode,
           ),
       )

   template = SnapTemplate(
       id="t1_qc", version="1.0", title="T1w of {sub}",
       boards=[BoardTemplate(title="T1w", elements=[
           ElementTemplate(RowElement(), content=[view("x"), view("z")]),
       ])],
   )

The files created by ``render`` are written in the ``work_dir`` given to
:meth:`~snapcheck.template.SnapTemplate.instantiate`, or in a temporary directory kept as long as
the snaps. The elements display them, like the other files, until the snaps are saved: the files
are then copied in the snap files.


References, not code
--------------------

A template never contains python code: its hooks are **references**, resolved when it is applied.

``"package.module:function"``
   A function of an importable module.
``"path/to/hooks.py:function"``
   A function of a python file. A relative path is relative to the directory of the template file.

A function can be given directly: it is replaced by its reference. A function defined in a script
(module ``__main__``), a lambda or a nested function works, but the template cannot be saved: move
it to a module or to a python file next to the template.

.. warning:: Applying a template runs the functions it refers to: only use trusted templates.


Template files
==============

A template can be written in a **python file** that defines it in a variable named ``template`` (or
a function with this name returning it). Its hooks can be defined in the same file. It is the
easiest way to write and version a template.

It can also be saved in a ``.snpt`` file (:meth:`~snapcheck.template.SnapTemplate.save`): a zip
archive with the template in JSON (``template.json``) and the **static files** it displays
(``content/``), for example a logo or a reference image given as a
:class:`~snapcheck.snap.elements.FileElement` without source. The references to python files are
made relative to the ``.snpt`` file.

.. code-block:: python

   from snapcheck.template import load_template

   template = load_template("qc_template.py")   # or a .snpt file
   template.save("qc.snpt")


Command line
============

``snapcheck-create`` (or ``python -m snapcheck.template``) applies a template file to a content
directory:

.. code-block:: shell

   snapcheck-create qc_template.py /data/qc --dry-run          # check
   snapcheck-create qc_template.py /data/qc -o snaps/          # create the snaps in snaps/
   snapcheck-create qc.snpt /data/qc -o snaps/ -v sub=sub01    # only sub01

Options: ``-v NAME=VALUE`` to set a variable (repeatable), ``--work-dir`` for the files created by
the hooks, ``--keep-going`` to skip the missing or ambiguous files, ``--attribute`` for the name of
the template in a python file.


Opening images in the application
=================================

When the application opens an image, or a directory, instead of a snap, it creates the snap with a
built-in template (:mod:`snapcheck.template.defaults`): a board for the image, or a board per image
of the directory. See :func:`~snapcheck.snap.snap.new_infered_snap`.
