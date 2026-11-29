# Python API

```python
import css2table
```

The package exports the functions below. The modules `css2table.cascade`,
`css2table.convert` and `css2table.values` are internal; their contents may
change in any release.

The functions keep no state between calls except a cache of compiled
stylesheets (the last 64), which makes converting several
pages of one site in the same process about twice as fast.

## `convert(html, viewport_width=800, base_url=None, load_stylesheet=None) -> str`

Converts one page.

| Parameter | Type | Meaning |
| --- | --- | --- |
| `html` | `str` or `bytes` | The page. Bytes are decoded by lxml, which honours a `<meta charset>` in the document. |
| `viewport_width` | `int` | Assumed screen width in pixels. Decides which media queries apply and is used to estimate widths (`auto-fill` grids, wrapping flex rows, sliders). |
| `base_url` | `str` or `None` | If given, relative links and image URLs are made absolute against it; a `<base href>` in the page is honoured. |
| `load_stylesheet` | callable or `None` | `load_stylesheet(url) -> str or None`: returns the CSS for a `<link rel="stylesheet">` or `@import`. The URL is the `href` as written in the page, made absolute against `base_url` if one is given; `@import` URLs are resolved against the importing stylesheet. Without a loader only `<style>` blocks and `style` attributes are used. |

Returns the converted page: HTML 4.01 Transitional with a doctype and a
`<meta http-equiv="Content-Type" content="text/html; charset=utf-8">`. The
output contains no JavaScript, no `class` attributes and only minimal inline
styles.

```python
from css2table import convert

html4 = convert('''
<style>.row { display: flex; gap: 10px } .row > * { flex: 1 }</style>
<div class="row"><div>left</div><div>right</div></div>
''')
```

## `convert_file(path, viewport_width=800, base_url=None, load_stylesheet=None) -> str`

Reads a saved page from `path` and converts it like `convert()`. Unless a
`load_stylesheet` is given, linked stylesheets are read from disk relative to
the directory of `path` (see `file_loader`). This matches pages saved with
"Save page as..." in a browser (`page.html` plus `page_files/`).

```python
from css2table import convert_file, encode

html4 = convert_file('saved/news.html', viewport_width=640)
open('news-legacy.html', 'wb').write(encode(html4, 'iso-8859-1'))
```

## `encode(html4, encoding='utf-8') -> bytes`

Encodes a converted page for a legacy browser: replaces the charset in the
page's `Content-Type` meta tag with `encoding` and encodes the text.
Characters that the encoding cannot represent become numeric character
references such as `&#8364;`.

Old browsers often handle `iso-8859-1` or `windows-1252` better than UTF-8.
When serving the result over HTTP, send the same charset in the
`Content-Type` header.

## `file_loader(base_dir) -> StylesheetLoader`

Returns a loader for `load_stylesheet` that reads files relative to
`base_dir` (absolute paths are used as they are). `http://` and `https://`
URLs are not fetched and return `None`, as do files that cannot be read.
Files are decoded as UTF-8; invalid bytes are replaced.

To load stylesheets from the network (e.g. in a proxy), pass your own loader:

```python
import urllib.request
from css2table import convert

def fetch_css(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.read().decode('utf-8', 'replace')
    except OSError:
        return None

html4 = convert(page_bytes, base_url='https://example.org/news/',
                load_stylesheet=fetch_css)
```

## `StylesheetLoader`

Type alias for the loader callback: `Callable[[str], Optional[str]]`.

## `DEFAULT_VIEWPORT_WIDTH`

The screen width assumed when none is given: `800`.

## `__version__`

The package version as a string, e.g. `'0.1.0'`.

## Command line

Installing the package adds a `css2table` command (also available as
`python -m css2table`):

```sh
css2table page.html -o page-legacy.html
css2table page.html --width 640 --encoding iso-8859-1 --base-url https://example.org/
curl -s https://example.org/ | css2table - > legacy.html
```

| Option | Meaning |
| --- | --- |
| `-o`, `--output` | Output file (default: standard output). |
| `-w`, `--width` | Assumed screen width in px (default: 800). |
| `--base-url` | Base URL for relative links and images. |
| `--encoding` | Output character set (default: `utf-8`). |
| `--version` | Print the version. |

Linked stylesheets are loaded from local files relative to the input file (or
the current directory when reading from standard input).
