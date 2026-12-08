# Build documentation sources

These wiki-ready Markdown pages document the Sprint 06 release snapshot. The
[navigation page](Index.md) lists the sources in reading order. For current
setup, builds and tests, see the [maintained guides](../README.md#maintained-guides).

The [renderer](render_pdf.py) writes to
[`Deliverables/sprint-06/build-documentation.pdf`](../../Deliverables/sprint-06/build-documentation.pdf).
It replaces the PDF at that path. Use a disposable checkout to preserve the
submitted copy.

With uv installed, run from `Documentation/build-documentation/` in that checkout.
The command uses Python 3.12 and installs ReportLab 5.1.0 in an isolated environment.

~~~bash
uv run --no-project --python 3.12 --with 'reportlab==5.1.0' python3 render_pdf.py
~~~
