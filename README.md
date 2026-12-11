# css2table

Converts the CSS layout of modern web pages into HTML 4.01 with tables, so that
browsers from around 2001 (IE 5/6, Netscape 4, Opera 5) show a similar layout.
The output contains no JavaScript and only simple inline styles (CSS1).

This is the first prototype of the converter. `examples/proxy.py` is a simple
proxy for interactive testing (see below); there is no production proxy yet.

## Approach

css2table **does not compute a layout** and does not use a headless browser.
Instead it translates the geometric constraints of the CSS directly into table
properties. The legacy browser then adapts the tables to the window size and
font size by itself.

1. Parse the HTML with `lxml`.
2. Read CSS from `<style>`, `<link>` and `@import` with `tinycss2`, match rules with
   `cssselect2` and resolve the cascade ourselves (specificity, `!important`,
   inline styles, inheritance, `var()`, `all`, `revert`, media queries for an
   assumed screen width).
3. Decide per element: flex and grid containers become tables; blocks with a
   background, padding or width become single-cell tables; everything else is
   kept (with an HTML4 tag where needed).
4. Output fonts and colors as `<font>`, `bgcolor`, `align`, `<b>`, `<i>` etc. A
   `style` attribute only carries what HTML cannot express, so the page does not
   repeat its formatting: `text-decoration`, `background-color` of non-table
   elements, `normal` weight or style, pixel font sizes between the seven
   `<font size>` steps, the color of underlined links, and fonts inside
   elements that cannot hold a `<font>` (lists, tables, form fields).

| CSS | Table |
| --- | --- |
| `display: flex` (row) | one `<tr>`, one `<td>` per child |
| `flex-direction: column` | one `<tr>` per child |
| `flex: 1`, `flex-grow` | `<td width="x%">` proportionally |
| `width` / `flex-basis` | `<td width>` in px or % |
| `justify-content` | empty spacer cells (`center`, `space-between`, ...) |
| `align-items` / `align-self` | `valign` |
| `flex-wrap: wrap`, rows wider than the screen (sliders, scrolling menus) | lines based on estimated widths (short texts by character count), one table per line |
| `gap` | empty cells between flex items (cellspacing in grids) |
| `grid-template-columns` (px, %, fr, `repeat()`, `minmax()`, `auto-fill`) | column widths; `fr` becomes a percentage |
| `grid-column` / `grid-row` (`span`, line numbers) | `colspan` / `rowspan` |
| `grid-template-areas` / `grid-area` | grid with `colspan` / `rowspan` |
| `display: table` / `table-row` / `table-cell` | real table rows and cells |
| `text-transform` | text converted to upper/lower case |
| `grid-auto-flow: column` without a column template | one column per item |
| named grid lines (`[content-start]`) | resolved like line numbers; items on the same lines share a cell |
| rows of cards wider than the screen (min-width, fixed-width cards, wide column-flow tracks) | fewer columns or wrapped lines |
| `img` `width` in CSS | replaces the width attribute (often the file's size) |
| `max-width` + `margin: 0 auto` | `<table width="…" align="center">` (full width if `max-width` is wider than the screen) |
| `padding` | `cellpadding` (average of the four sides; top and bottom count at most as much as left/right) |
| horizontal `margin` / `padding` of inline elements | up to three `&nbsp;` |
| `border` | `border` + `bordercolor` |
| `background(-color)`, including gradients | `bgcolor` (first color) |
| `color`, `font-family`, `font-size`, `font-weight` | `<font color face size>`, `<b>`, `<i>` |
| `font-family` with web fonts (`@font-face`) or modern system fonts | `face` keeps at most two fonts installed on systems around 2001 (Arial, Verdana, Georgia, …); generic families become Arial/Times/Courier |
| `<picture>` / `srcset` | the `<img>` inside is kept; without `src`, the widest `srcset` image that fits the screen is used |
| `calc()`, `min()`, `max()`, `clamp()` | evaluated; with percentages only the percentage part is kept (`calc(50% - 1rem)` → 50%) |
| `position: fixed` at the top (headers), `position: absolute` | kept in the normal flow |
| `::before` / `::after` with text (`content: ":"`, `" · "`, `attr()`) | the text; icon font glyphs, empty or absolutely positioned pseudo-elements are left out |
| horizontal `margin` between flex items | added to the gap cell between them |
| `flex-wrap: wrap` with plain text items (lists of names, tags) | running text that the browser wraps |
| grid with an item spanning all rows (`"icon content" "icon stats"`) | one row; the items of the other columns are stacked in their column |
| `p` / `h1`–`h6` with `margin: 0` | `<div>` (inline headings: `<span>`), so no blank lines appear |
| `max-height` of images | smaller `width`/`height` with the same aspect ratio |
| transparent `border-color` | no border |
| `display: none`, closed `<details>`, off-screen elements (skip links, off-canvas menus, `translate(±100%)`, `scale(0)`), bottom-anchored or full-screen `position: fixed` overlays, `<script>`, `<iframe>`, `<video>`, `<svg>` | dropped |

Pages that are already written in HTML 4 stay as they are: presentational
attributes (`<font>`, `bgcolor`, `align`, `<body text link vlink>`) take part
in the cascade, and pages with an old or missing doctype are read in quirks
mode, where tables do not inherit font size and alignment from outside. The
link colors of `<body>` are kept, `&nbsp;` is kept, and table cells inside
centered content set their own alignment, since legacy browsers differ in
whether cells inherit it.

## Usage

```sh
pip install -e '.[test]'
python -m css2table page.html -o page-legacy.html
python -m css2table page.html --width 640 --encoding iso-8859-1 --base-url https://example.org/
```

- `--width`: assumed screen width in pixels (default 800) for media queries and
  for estimates such as `auto-fill` or `flex-wrap`.
- `--base-url`: makes relative links and images absolute.
- `--encoding`: character set of the output; characters that cannot be encoded
  become `&#…;`.

Linked stylesheets are only loaded from local files relative to the input.
Compiled stylesheets are cached in the process (the last 64), so converting
several pages of the same site in one process is about twice as fast.

As a library:

```python
from css2table import convert
html4 = convert(open('page.html', 'rb').read(), viewport_width=800)
```

## Sample proxy

`examples/proxy.py` is a small HTTP proxy for trying the converter
interactively. It converts HTML pages with `convert()` and passes images,
stylesheets and all other files through unchanged. It needs only the standard
library besides css2table.

```sh
pip install -e .
python examples/proxy.py                    # http://127.0.0.1:8080/
python examples/proxy.py --host 0.0.0.0 --port 8080 --width 640 --encoding iso-8859-1
```

- In a legacy browser, set the machine running the script as the HTTP proxy
  and browse as usual. Since old browsers cannot speak current TLS, the proxy
  fetches `http://` URLs over `https://` first (falling back to plain http) and
  rewrites `https://` links in converted pages to `http://`
  (`--no-https-upgrade` turns this off).
- Without proxy settings, open `http://localhost:8080/` and enter a URL, or go
  to `http://localhost:8080/https://example.org/` directly. Links and images
  then lead back through the proxy, which also allows a quick check in a
  modern browser. Requests for server-relative paths such as `/favicon.ico`
  are resolved against the page in the `Referer`. Service workers that another
  app on the same address registered get a 404, so the browser removes them.
- Linked stylesheets are fetched over the network and cached in memory.

It is a test tool: there is no access control, so only listen on addresses
that untrusted machines cannot reach.

## Examples and tests

`examples/grid.html` and `examples/flex.html` are test pages with typical grid
and flexbox layouts; `examples/out/` contains the converted versions.

`tests/pages/` contains small test pages that rebuild the layout patterns of
real news sites (fixed headers, sliders, CSS tables, utility classes, ...)
with neutral text; `tests/test_pages.py` checks the conversion of each
pattern. The saved real-world pages themselves go in `testpages/` (not checked
in, see [testpages/README.md](testpages/README.md)).

```sh
python -m pytest
python tools/testpages.py
```

## Known limitations

- No JavaScript: content that is only created by scripts is missing.
- `flex-wrap` and `auto-fill` rely on estimated widths; without known widths
  everything stays on one line.
- In grids, `gap` becomes `cellspacing` and therefore also appears at the table edges.
- Margins between blocks are ignored (except zero margins of paragraphs and
  headings, and margins between flex items); `padding` is a single value per box.
- `position: absolute`, `transform`, floats of blocks (except as `align`) and
  pseudo-elements without text are not reproduced. Whether a positioned element
  is off-screen is a heuristic (large negative offsets, `translate(±100%)`,
  `clip`, `opacity: 0`).
- Dropdown menus that are hidden only via `:hover` or JavaScript remain visible.
- A `max-width` smaller than the screen width becomes a fixed pixel width.
- Boxes that end up empty (icons from icon fonts or `::before`) are removed.
- Image formats are not converted: WebP, AVIF or SVG images need a later
  conversion step (e.g. in the proxy) to show up in legacy browsers.
