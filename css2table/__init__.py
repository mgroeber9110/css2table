"""css2table: convert the CSS layouts of modern web pages into HTML4 tables.

The result is HTML 4.01 without JavaScript and with only minimal inline
styles, so browsers from around 2001 (IE 5/6, Netscape 4, Opera 5) show a
layout similar to the original page.

Public API:

- :func:`convert` -- convert HTML text or bytes.
- :func:`convert_file` -- convert a saved page, loading its stylesheets from disk.
- :func:`encode` -- encode the result for a given character set.
- :func:`file_loader` -- stylesheet loader that reads local files.
- :data:`DEFAULT_VIEWPORT_WIDTH` -- screen width assumed by default (800 px).

Everything else (the modules ``cascade``, ``convert`` and ``values``) is
internal and may change between releases.
"""

from .api import StylesheetLoader, convert_file, encode, file_loader
from .convert import DEFAULT_VIEWPORT_WIDTH, convert

__version__ = '0.1.0'

__all__ = ['convert', 'convert_file', 'encode', 'file_loader', 'StylesheetLoader',
           'DEFAULT_VIEWPORT_WIDTH', '__version__']
