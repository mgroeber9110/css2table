"""Convenience functions around :func:`css2table.convert`.

These cover the steps that every caller needs besides the conversion itself:
loading linked stylesheets from disk, converting a saved page file and
encoding the result for a legacy browser.
"""

import os
from typing import Callable, Optional, Union
from urllib.parse import urlparse

from .convert import DEFAULT_VIEWPORT_WIDTH, convert

#: Type of the ``load_stylesheet`` callback: URL or path -> CSS text, or
#: ``None`` if the stylesheet is not available.
StylesheetLoader = Callable[[str], Optional[str]]

_META_UTF8 = 'charset=utf-8'


def file_loader(base_dir: Union[str, 'os.PathLike[str]']) -> StylesheetLoader:
    """Return a stylesheet loader that reads files below ``base_dir``.

    Relative ``href`` values are resolved against ``base_dir``; absolute
    paths are used as they are. ``http(s)://`` URLs are not fetched (network
    access is left to the caller, e.g. a proxy) and yield ``None``, as do
    files that cannot be read. Files are decoded as UTF-8, replacing invalid
    bytes.

    Example::

        loader = file_loader('saved/page_files/..')
        html4 = convert(html, load_stylesheet=loader)
    """
    base_dir = os.fspath(base_dir)

    def load(href: str) -> Optional[str]:
        if urlparse(href).scheme in ('http', 'https'):
            return None
        path = href if os.path.isabs(href) else os.path.join(base_dir, href)
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                return f.read()
        except OSError:
            return None
    return load


def convert_file(path: Union[str, 'os.PathLike[str]'],
                 viewport_width: int = DEFAULT_VIEWPORT_WIDTH,
                 base_url: Optional[str] = None,
                 load_stylesheet: Optional[StylesheetLoader] = None) -> str:
    """Convert a saved HTML file, loading its stylesheets from disk.

    Like :func:`css2table.convert`, but reads the page from ``path``. Unless
    ``load_stylesheet`` is given, linked stylesheets are read with
    :func:`file_loader` relative to the directory of ``path`` (the layout
    of pages saved with "Save page as..." in a browser).

    Returns the converted page as text; use :func:`encode` to turn it into
    bytes for a legacy browser.
    """
    with open(path, 'rb') as f:
        html = f.read()
    if load_stylesheet is None:
        load_stylesheet = file_loader(os.path.dirname(os.path.abspath(path)))
    return convert(html, viewport_width=viewport_width, base_url=base_url,
                   load_stylesheet=load_stylesheet)


def encode(html4: str, encoding: str = 'utf-8') -> bytes:
    """Encode converted HTML for a legacy browser.

    Sets the charset in the page's ``<meta http-equiv="Content-Type">`` to
    ``encoding`` and encodes the text. Characters that the encoding cannot
    represent become numeric character references (``&#8364;``), which
    browsers of the time display correctly even on ``iso-8859-1`` pages.
    """
    html4 = html4.replace(_META_UTF8, 'charset=' + encoding, 1)
    return html4.encode(encoding, errors='xmlcharrefreplace')
