"""Convert modern HTML/CSS pages into HTML4 with a table layout.

No layout is computed. Instead, the geometric constraints of the CSS
(flexbox, grid, widths, gaps) are translated into table attributes, so the
legacy browser adapts the page to the window size and fonts by itself.
"""

import re
from dataclasses import dataclass
from typing import Callable, Optional, Union

import lxml.html
import tinycss2
from lxml import etree

from .cascade import Style, StyleResolver
from .values import (HTML_FONT_SIZES, MATH_FUNCTIONS, color, font_face, html_font_size, length, px, tokens,
                     split_commas, transparent)

DOCTYPE = ('<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN" '
           '"http://www.w3.org/TR/html4/loose.dtd">')

HTML4_TAGS = {
    'a', 'abbr', 'acronym', 'address', 'b', 'big', 'blockquote', 'br', 'button',
    'caption', 'center', 'cite', 'code', 'col', 'colgroup', 'dd', 'del', 'dfn',
    'div', 'dl', 'dt', 'em', 'fieldset', 'font', 'form', 'h1', 'h2', 'h3', 'h4',
    'h5', 'h6', 'hr', 'i', 'img', 'input', 'ins', 'kbd', 'label', 'legend', 'li',
    'map', 'area', 'menu', 'ol', 'optgroup', 'option', 'p', 'pre', 'q', 's',
    'samp', 'select', 'small', 'span', 'strike', 'strong', 'sub', 'sup', 'table',
    'tbody', 'td', 'textarea', 'tfoot', 'th', 'thead', 'tr', 'tt', 'u', 'ul', 'var',
}
RENAME = {'header': 'div', 'footer': 'div', 'nav': 'div', 'main': 'div',
          'section': 'div', 'article': 'div', 'aside': 'div', 'figure': 'div',
          'figcaption': 'div', 'hgroup': 'div', 'details': 'div', 'summary': 'div',
          'mark': 'span', 'time': 'span', 'data': 'span', 'output': 'span'}
# Elements without an HTML4 equivalent; dropped together with their content
DROP = {'script', 'style', 'link', 'meta', 'iframe', 'object', 'embed', 'video',
        'audio', 'canvas', 'svg', 'math', 'template', 'source', 'track', 'base',
        'dialog', 'head', 'title', 'frame', 'frameset', 'portal'}
# Elements whose content is kept without the element itself
TRANSPARENT = {'picture', 'noscript', 'slot'}
VOID = {'br', 'hr', 'img', 'input', 'col', 'area'}
INLINE_TAGS = {'a', 'abbr', 'acronym', 'b', 'big', 'button', 'cite', 'code', 'del',
               'dfn', 'em', 'font', 'i', 'img', 'input', 'ins', 'kbd', 'label', 'q',
               's', 'samp', 'select', 'small', 'strike', 'strong', 'sub', 'sup',
               'textarea', 'tt', 'u', 'var'}

# Containers whose content can move directly into a table cell
BOX_MERGE = {'div', 'section', 'article', 'header', 'footer', 'nav', 'main',
             'aside', 'figure', 'hgroup', 'span'}
CELL_MERGE = BOX_MERGE | {'li', 'dt', 'dd'}

ALIGN_TAGS = {'div', 'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'td', 'th'}
BOLD_TAGS = {'b', 'strong', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'th'}
ITALIC_TAGS = {'i', 'em', 'cite', 'var', 'dfn', 'address'}
# No <font> may be inserted into these elements
NO_FONT = {'table', 'tr', 'tbody', 'thead', 'tfoot', 'ul', 'ol', 'dl', 'select',
           'textarea', 'optgroup', 'option', 'colgroup', 'html'} | VOID
MARGIN_TAGS = {'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
ROW_TAGS = {'table', 'tr', 'tbody', 'thead', 'tfoot'}
NO_TEXT = {'table', 'tr', 'tbody', 'thead', 'tfoot', 'ul', 'ol', 'dl', 'select'}

GLOBAL_ATTRS = {'id', 'title', 'lang', 'dir'}
TAG_ATTRS = {
    'a': {'href', 'name'},
    'img': {'src', 'alt', 'width', 'height', 'border', 'align', 'usemap'},
    'form': {'action', 'method', 'enctype', 'name'},
    'input': {'type', 'name', 'value', 'size', 'maxlength', 'checked', 'disabled', 'readonly'},
    'button': {'type', 'name', 'value', 'disabled'},
    'select': {'name', 'size', 'multiple', 'disabled'},
    'option': {'value', 'selected', 'disabled'},
    'optgroup': {'label'},
    'textarea': {'name', 'rows', 'cols', 'disabled', 'readonly'},
    'label': {'for'},
    'table': {'width', 'border', 'cellpadding', 'cellspacing', 'align', 'bgcolor', 'summary'},
    'tr': {'align', 'valign', 'bgcolor'},
    'td': {'colspan', 'rowspan', 'width', 'height', 'align', 'valign', 'bgcolor', 'nowrap'},
    'th': {'colspan', 'rowspan', 'width', 'height', 'align', 'valign', 'bgcolor', 'nowrap'},
    'col': {'span', 'width'}, 'colgroup': {'span', 'width'},
    'ol': {'start', 'type'}, 'ul': {'type'}, 'li': {'value', 'type'},
    'map': {'name'}, 'area': {'shape', 'coords', 'href', 'alt'},
    'blockquote': {'cite'}, 'q': {'cite'},
}
INPUT_TYPES = {'text', 'password', 'checkbox', 'radio', 'submit', 'reset',
               'file', 'hidden', 'image', 'button'}

# -webkit-box is mostly used for line clamping (-webkit-line-clamp) on blocks
NBSP = '\u00a0'
BLOCK_DISPLAYS = {'block', 'list-item', 'flex', 'grid', 'table', 'flow-root', '-webkit-box'}
LAYOUT_DISPLAYS = {'flex', 'inline-flex', 'grid', 'inline-grid', 'table', 'inline-table'}
ROW_GROUPS = {'table-header-group', 'table-row-group', 'table-footer-group'}
VALIGN = {'center': 'middle', 'flex-end': 'bottom', 'end': 'bottom',
          'self-end': 'bottom', 'baseline': 'baseline'}

#: Screen width in pixels that is assumed when none is given.
DEFAULT_VIEWPORT_WIDTH = 800

# Text shorter than this counts as a "label" and is not wrapped
SHORT_TEXT = 40


def text_ctx(s):
    """The font properties of a style that matter to legacy browsers."""
    align = (s['text-align'] or 'left').lower()
    align = {'start': 'left', 'end': 'right', '-webkit-center': 'center'}.get(align, align)
    weight = (s['font-weight'] or 'normal').lower()
    return {
        'color': color(s['color']) or '#000000',
        'face': font_face(s['font-family']),
        'size': round(s.font_size),
        'bold': weight in ('bold', 'bolder') or (weight.isdigit() and int(weight) >= 600),
        'italic': s['font-style'] in ('italic', 'oblique'),
        'align': align if align in ('left', 'center', 'right', 'justify') else 'left',
    }


DEFAULT_CTX = text_ctx(Style())


@dataclass
class Item:
    """Child of a flex or grid container (an element or loose text)."""
    el: object
    style: Style
    text: str = ''


def collapse(text):
    # Not \s: that would also collapse non-breaking spaces
    return re.sub(r'[ \t\n\r\f]+', ' ', text)


def sub(parent, tag, **attrs):
    node = etree.SubElement(parent, tag)
    for k, v in attrs.items():
        node.set(k, str(v))
    return node


def make(tag, **attrs):
    node = etree.Element(tag)
    for k, v in attrs.items():
        node.set(k, str(v))
    return node


def text_width(text, font_size):
    """Rough width of a short text: average glyph width plus some spacing."""
    return len(text) * font_size * 0.55 + 2 * font_size


def transform(text, s):
    """Apply text-transform (uppercase labels are common in teasers)."""
    mode = s['text-transform']
    if mode == 'uppercase':
        return text.upper()
    if mode == 'lowercase':
        return text.lower()
    if mode == 'capitalize':
        return re.sub(r'\b\w', lambda m: m.group().upper(), text)
    return text


def add_text(node, text):
    if not text:
        return
    if len(node):
        node[-1].tail = (node[-1].tail or '') + text
    else:
        node.text = (node.text or '') + text


def pct(value):
    return '%d%%' % max(1, round(value))


class Converter:
    def __init__(self, doc, viewport_width=800, load_stylesheet=None):
        self.doc = doc
        self.viewport = viewport_width
        self.styles = StyleResolver(doc, viewport_width, load_stylesheet)
        # Text alignment that the converted page passes on at the current
        # position; table cells inherit it in many browsers
        self.out_align = 'left'
        self.link_color = color(self.styles.link_color)

    def cell_ctx(self):
        """What the content of a new table cell starts with: legacy browsers
        reset the font in tables. Some pass on the alignment and some do not,
        so inside centered or right-aligned content each cell sets its own."""
        return dict(DEFAULT_CTX, align='left' if self.out_align == 'left' else None)

    def style(self, el):
        return self.styles.style(el)

    # -- Document -----------------------------------------------------------

    def build(self):
        html = make('html')
        head = sub(html, 'head')
        title = self.doc.find('.//title')
        if title is not None and title.text:
            sub(head, 'title').text = collapse(title.text).strip()

        src = self.doc.find('body')
        if src is None:
            src = self.doc
        bs = self.style(src)
        body = sub(html, 'body')
        bg = color(bs['background-color']) or color(self.style(self.doc)['background-color'])
        if bg:
            body.set('bgcolor', bg)
        ctx = text_ctx(bs)
        if ctx['color'] != DEFAULT_CTX['color']:
            body.set('text', ctx['color'])
        if self.link_color:
            body.set('link', self.link_color)
            for attr in ('vlink', 'alink'):
                value = color(src.get(attr))
                if value:
                    body.set(attr, value)
        margin = px(bs['margin-left'], bs.font_size)
        if margin is not None and margin != 8:
            m = str(round(margin))
            for attr in ('leftmargin', 'topmargin', 'marginwidth', 'marginheight'):
                body.set(attr, m)
        avail = self.viewport - 2 * (margin if margin is not None else 8)

        inner, ctx = self.apply_text(body, ctx, DEFAULT_CTX)
        if bs['display'] in LAYOUT_DISPLAYS:
            inner.append(self.layout(src, bs, avail))
        else:
            self.emit_children(src, inner, avail, ctx)
        return html

    # -- Elements -----------------------------------------------------------

    def visible(self, el, s):
        if not isinstance(el.tag, str) or el.tag in DROP:
            return False
        if s['display'] == 'none' or s['visibility'] in ('hidden', 'collapse'):
            return False
        parent = el.getparent()
        if parent is not None and parent.tag == 'details' and parent.get('open') is None \
                and el.tag != 'summary':
            return False  # closed <details>: only the summary shows
        position = s['position']
        if position in ('absolute', 'fixed') and (self.offscreen(s) or s['opacity'] == '0'):
            return False
        if position == 'fixed' and (s['top'] in (None, 'auto') or s['bottom'] not in (None, 'auto')):
            # Overlays anchored to the bottom or covering the screen: cookie
            # banners, "back to top" buttons, modal dialogs
            return False
        # Anything else that is fixed (typically a header at the top) and
        # absolutely positioned stays in the normal flow.
        return True

    def offscreen(self, s):
        """Is a positioned element moved out of view (skip links, screen reader text, menus)?"""
        fs = s.font_size
        w, h = px(s['width'], fs), px(s['height'], fs)
        if (w is not None and w <= 1) or (h is not None and h <= 1):
            return True
        for side, size in (('top', h), ('left', w), ('right', w)):
            offset = px(s[side], fs)
            # far outside, or moved out by at least its own size (off-canvas menus)
            if offset is not None and (offset <= -999 or (size and offset <= -size)):
                return True
        if self.transformed_away(s['transform']):
            return True
        return 'rect(0' in (s['clip'] or '').replace(' ', '') or 'inset(50%' in (s['clip-path'] or '')

    def transformed_away(self, value):
        """translate() by its full size (calc(100% + 10px) too) or scale(0)."""
        for t in tokens(value or ''):
            if t.type != 'function':
                continue
            args = [a for a in split_commas(t.arguments) if a]
            if t.lower_name.startswith('translate') and args:
                size = length(args[0][0])
                if size and size[0] == '%' and abs(size[1]) >= 100:
                    return True
            elif t.lower_name.startswith('scale') and args:
                if all(a[0].type == 'number' and a[0].value == 0 for a in args[:1]):
                    return True
        return False

    def emit_children(self, el, out, avail, ctx, pre=False):
        s = self.style(el)
        self.add_source_text(out, s.pseudo.get('before'), s, pre)
        self.add_source_text(out, el.text, s, pre)
        for child in el:
            if isinstance(child.tag, str):
                self.emit(child, out, avail, ctx)
            self.add_source_text(out, child.tail, s, pre)
        self.add_source_text(out, s.pseudo.get('after'), s, pre)

    def add_source_text(self, out, text, s, pre=False):
        if not text or (out.tag in NO_TEXT and not text.strip()):
            return
        add_text(out, transform(text if pre else collapse(text), s))

    def emit(self, el, out, avail, ctx, boxed=False, shrink=False):
        s = self.style(el)
        if not self.visible(el, s):
            return
        tag = el.tag.lower()
        display = s['display']
        if tag in TRANSPARENT or display == 'contents':
            self.emit_children(el, out, avail, ctx)
            return
        saved, self.out_align = self.out_align, ctx['align']
        if display in LAYOUT_DISPLAYS and tag != 'table':
            node = self.layout(el, s, avail, shrink)
        elif not boxed and display in BLOCK_DISPLAYS and self.needs_box(tag, s):
            node = self.box(el, s, avail, ctx, shrink)
        else:
            node = self.plain(el, s, avail, ctx)
            if display not in BLOCK_DISPLAYS:
                self.inline_space(node, s)
        self.out_align = saved
        out.append(node)

    def inline_space(self, node, s):
        """Horizontal margin and padding of inline elements as non-breaking spaces.

        Without this, menu links that are spaced only by CSS run together.
        """
        def spaces(side):
            n = sum(px(s[prop + side], s.font_size) or 0 for prop in ('margin-', 'padding-'))
            return NBSP * min(3, round(n / (s.font_size * 0.3)))
        left, right = spaces('left'), spaces('right')
        # Put the spaces inside the <font> that carries the element's font size
        while not (node.text or '').strip() and len(node) == 1 and node[0].tag in ('font', 'b', 'i'):
            node = node[0]
        if left:
            node.text = left + (node.text or '')
        if right:
            if len(node):
                node[-1].tail = (node[-1].tail or '') + right
            else:
                node.text = (node.text or '') + right

    def out_tag(self, el, s):
        tag = el.tag.lower()
        if tag in RENAME:
            return RENAME[tag]
        if tag == 'span' and s['display'] in BLOCK_DISPLAYS:
            return 'div'
        if tag in MARGIN_TAGS and s['display'] in BLOCK_DISPLAYS and all(
                px(s['margin-' + side], s.font_size) == 0 for side in ('top', 'bottom')):
            return 'div'  # paragraph or heading without the blank lines around it
        if tag in MARGIN_TAGS and s['display'] in ('inline', 'inline-block'):
            return 'span'  # e.g. a title next to a badge
        if tag in ('ul', 'ol', 'li') and s['list-style-type'] == 'none':
            return 'div'  # list without bullets
        if tag in HTML4_TAGS:
            return tag
        return 'div' if s['display'] in BLOCK_DISPLAYS else 'span'

    def copy_attrs(self, el, node):
        tag = node.tag
        allowed = GLOBAL_ATTRS | TAG_ATTRS.get(tag, set())
        for key, value in el.attrib.items():
            key = key.lower()
            if key in allowed:
                node.set(key, value)
        if tag == 'img' and not node.get('src'):
            src = el.get('data-src') or self.pick_srcset(el.get('srcset') or el.get('data-srcset'))
            if src:
                node.set('src', src)
        if tag == 'input' and (node.get('type') or 'text').lower() not in INPUT_TYPES:
            node.set('type', 'text')

    def pick_srcset(self, srcset):
        """Pick an image from a srcset: the widest that fits the screen, else the lowest density."""
        widths, densities = [], []
        for entry in (srcset or '').split(','):
            parts = entry.split()
            if not parts:
                continue
            descriptor = parts[1] if len(parts) > 1 else '1x'
            try:
                value = float(descriptor[:-1])
            except ValueError:
                continue
            (widths if descriptor.endswith('w') else densities).append((value, parts[0]))
        if widths:
            fitting = [w for w in widths if w[0] <= self.viewport]
            return max(fitting)[1] if fitting else min(widths)[1]
        return min(densities)[1] if densities else None

    def plain(self, el, s, avail, ctx):
        """Keep the element with the same (or a similar HTML4) tag."""
        tag = self.out_tag(el, s)
        node = make(tag)
        self.copy_attrs(el, node)
        extra = []
        bg = color(s['background-color'])
        if bg:
            if tag in ('table', 'tr', 'td', 'th'):
                node.set('bgcolor', bg)
            else:
                extra.append('background-color:' + bg)
        decoration = s['text-decoration'] or s['text-decoration-line']
        if decoration:
            extra.append('text-decoration:' + decoration.split()[0])
        elif tag == 'a' and el.get('href'):
            extra.append('text-decoration:none')  # e.g. text-decoration: inherit from a block
        if tag == 'img':
            self.image_size(node, s, avail)
        elif tag == 'table' and not node.get('width'):
            width = length(s['width'], s.font_size)
            if width:
                node.set('width', str(round(width[1])) if width[0] == 'px' else pct(width[1]))
        if tag == 'table' and node.get('cellspacing') is None and s['border-collapse'] == 'collapse':
            node.set('cellspacing', '0')
        old = self.cell_ctx() if tag in ('td', 'th') else ctx
        if tag == 'a' and el.get('href'):
            # Legacy browsers give links their own color: set it explicitly
            # unless it is the link color of the page (<body link>)
            old = dict(old, color=self.link_color)
        inner, ctx = self.apply_text(node, text_ctx(s), old, extra)
        if tag not in VOID:
            pre = (s['white-space'] or '').startswith('pre')
            self.emit_children(el, inner, avail, ctx, pre)
        if tag in INLINE_TAGS and s['display'] in BLOCK_DISPLAYS:
            wrapper = make('div')
            wrapper.append(node)
            return wrapper
        return node

    def image_size(self, node, s, avail):
        """Image width from CSS; the width attribute is often the file's size."""
        width = length(s['width'], s.font_size)
        if width and width[1] > 0:
            if width[0] == 'px' and width[1] > avail:
                width = ('%', 100.0)
            node.set('width', str(round(width[1])) if width[0] == 'px' else pct(width[1]))
            height = length(s['height'], s.font_size)
            if height and height[0] == 'px':
                node.set('height', str(round(height[1])))
            elif 'height' in node.attrib:
                del node.attrib['height']  # keep the aspect ratio
            return
        try:
            attr = int(node.get('width', ''))
        except ValueError:
            return
        try:
            height = int(node.get('height', ''))
        except ValueError:
            height = 0
        max_height = length(s['max-height'], s.font_size)
        if height and max_height and max_height[0] == 'px' and 0 < max_height[1] < height:
            # Scale down to max-height and keep the aspect ratio
            scale = max_height[1] / height
            attr = round(attr * scale)
            node.set('width', str(attr))
            node.set('height', str(round(max_height[1])))
        if attr > avail and s['max-width'] not in (None, 'none'):
            # max-width: 100% shrinks large images to the container
            node.set('width', '100%')
            node.attrib.pop('height', None)

    def apply_text(self, node, new, old, extra=None):
        """Express font differences from `old` as HTML (<font>, <b>, <i>, align).

        The style attribute only carries what HTML cannot express: everything
        inside elements that cannot hold a <font> (lists, tables, form fields),
        `normal` weight or style, pixel font sizes between the seven <font
        size> steps, and the color of underlined links (the underline takes the
        color of the <a>, not of the <font> inside it).

        Returns the element the content belongs in, and the new context.
        """
        tag = node.tag
        css = []
        result = dict(old)
        if tag in ROW_TAGS:
            # Cells start with the default font in legacy browsers and set
            # their own: a font on the table or row would only repeat it
            new = dict(new, **{k: old[k] for k in ('color', 'face', 'size', 'bold', 'italic')})
        diff = {k for k in new if new[k] != old[k]}
        no_font = tag in NO_FONT

        font = {}
        if 'face' in diff and new['face']:
            font['face'] = new['face']
        if 'color' in diff:
            font['color'] = new['color']
        step = html_font_size(new['size'])
        if 'size' in diff and step != html_font_size(old['size']):
            font['size'] = str(step)
        bold = 'bold' in diff and new['bold'] and tag not in BOLD_TAGS
        italic = 'italic' in diff and new['italic'] and tag not in ITALIC_TAGS

        if 'color' in diff and (no_font or (tag == 'a' and 'text-decoration:none' not in (extra or []))):
            css.append('color:' + new['color'])
        if 'face' in diff and new['face'] and no_font:
            css.append('font-family:' + new['face'])
        if 'size' in diff and (no_font or 'size' not in font or HTML_FONT_SIZES[step - 1] != new['size']):
            css.append('font-size:%dpx' % new['size'])
        if 'bold' in diff and (no_font or not new['bold']):
            css.append('font-weight:' + ('bold' if new['bold'] else 'normal'))
        if 'italic' in diff and (no_font or not new['italic']):
            css.append('font-style:' + ('italic' if new['italic'] else 'normal'))
        if 'align' in diff and tag in ALIGN_TAGS:
            node.set('align', new['align'])
            result['align'] = new['align']
        if tag == 'center':
            result['align'] = 'center'
        css += extra or []
        if css:
            node.set('style', '; '.join(css))
        if no_font:
            return node, result

        inner = node
        if font and tag == 'font':
            node.attrib.update(font)  # a <font> of the page carries its own attributes
        elif font:
            inner = sub(inner, 'font', **font)
        if bold:
            inner = sub(inner, 'b')
        if italic:
            inner = sub(inner, 'i')
        for key in ('color', 'face', 'size', 'bold', 'italic'):
            result[key] = new[key]
        return inner, result

    # -- Boxes: background, padding, border, width ------------------------------

    def padding(self, s, avail):
        values = [px(s['padding-' + side], s.font_size, avail) or 0
                  for side in ('top', 'right', 'bottom', 'left')]
        # Average of the sides, with top and bottom limited to the horizontal
        # padding: a large padding-top is often room for a fixed header, which
        # the converted page shows in the normal flow
        top, right, bottom, left = (max(0, v) for v in values)
        # Small vertical padding (cards with py-2) still separates stacked items
        side = max(left, right, min(top, bottom, 8))
        return round((min(top, side) + right + min(bottom, side) + left) / 4)

    def border(self, s):
        if s['border-style'] in ('none', 'hidden'):
            return 0
        if s['border-color'] and transparent(s['border-color']):
            return 0  # an invisible border only keeps the space free
        width = s['border-width']
        named = {'thin': 1, 'medium': 3, 'thick': 5}
        return named.get(width) or round(px(width, s.font_size) or 0)

    def needs_box(self, tag, s):
        if tag in VOID or tag in ('table', 'ul', 'ol', 'dl', 'form', 'pre'):
            return False
        return bool(color(s['background-color']) or self.padding(s, None) or self.border(s)
                    or length(s['width'], s.font_size) or length(s['max-width'], s.font_size)
                    or s['float'] in ('left', 'right'))

    def box_width(self, s, avail, shrink=False):
        """Width and alignment of a table, plus the estimated width in pixels."""
        fs = s.font_size
        width, max_width = length(s['width'], fs), length(s['max-width'], fs)
        attr, est = None, avail
        if width:
            kind, n = width
            attr, est = (str(round(n)), n) if kind == 'px' else (pct(n), avail * n / 100)
        elif max_width:
            kind, n = max_width
            if kind == '%':
                attr, est = pct(n), avail * n / 100
            elif n >= min(avail, self.viewport):
                attr = '100%'  # max-width wider than the screen: just use the full width
            else:
                attr, est = str(round(n)), n
        elif not shrink and s['float'] not in ('left', 'right') and s['display'] not in (
                'inline-flex', 'inline-grid', 'inline-block'):
            attr = '100%'
        align = None
        if s['float'] in ('left', 'right'):
            align = s['float']
        elif (width or max_width) and s['margin-left'] == 'auto' and s['margin-right'] == 'auto':
            align = 'center'
        return attr, align, est

    def box_table(self, s, avail, shrink=False):
        pad, border = self.padding(s, avail), self.border(s)
        width, align, est = self.box_width(s, avail, shrink)
        table = make('table', cellspacing=0, cellpadding=pad, border=border)
        if width:
            table.set('width', width)
        if align:
            table.set('align', align)
        bg = color(s['background-color'])
        if bg:
            table.set('bgcolor', bg)
        if border and color(s['border-color']):
            table.set('bordercolor', color(s['border-color']))
        td = sub(sub(table, 'tr'), 'td', valign='top')
        return table, td, est - 2 * (pad + border)

    def box(self, el, s, avail, ctx, shrink=False):
        """Block with background/padding/width as a single-cell table."""
        table, td, inner_avail = self.box_table(s, avail, shrink)
        if el.tag in BOX_MERGE:
            holder, cctx = self.apply_text(td, text_ctx(s), self.cell_ctx())
            self.emit_children(el, holder, inner_avail, cctx)
        else:
            holder, cctx = self.apply_text(td, ctx, self.cell_ctx())
            self.emit(el, holder, inner_avail, cctx, boxed=True)
        return table

    # -- Flexbox and grid --------------------------------------------------

    def layout(self, el, s, avail, shrink=False):
        if s['display'] in ('grid', 'inline-grid'):
            return self.grid(el, s, avail, shrink)
        if s['display'] in ('table', 'inline-table'):
            return self.css_table(el, s, avail, shrink)
        return self.flex(el, s, avail, shrink)

    def table_cell(self, tr, item, container, avail):
        td = sub(tr, 'td', valign='top')
        if item.el is not None and item.style['white-space'] == 'nowrap':
            td.set('nowrap', 'nowrap')
        self.fill_cell(td, item, container, avail, shrink=True)

    def css_table(self, el, s, avail, shrink=False):
        """display: table on other elements (e.g. menus of table-cell items)."""
        root, table, cavail = self.frame(s, avail, shrink or s['display'] == 'inline-table')
        spacing = (s['border-spacing'] or '0').split()[0]
        if s['border-collapse'] != 'collapse':
            table.set('cellspacing', str(round(px(spacing, s.font_size) or 0)))
        tr = None
        for item in self.table_items(el):
            if item.el is not None and item.style['display'] == 'table-row':
                tr = sub(table, 'tr')
                for cell in self.items(item.el):
                    self.table_cell(tr, cell, item.style, cavail)
                tr = None
                continue
            if tr is None:
                tr = sub(table, 'tr')  # cells without a row form an anonymous row
            self.table_cell(tr, item, s, cavail)
        return root

    def table_items(self, el):
        out = []
        for item in self.items(el):
            if item.el is not None and item.style['display'] in ROW_GROUPS:
                out += self.table_items(item.el)
            else:
                out.append(item)
        return out

    def frame(self, s, avail, shrink):
        """Table for a layout container; nested when it has padding."""
        if self.padding(s, avail) or self.border(s):
            outer, td, inner = self.box_table(s, avail, shrink)
            table = sub(td, 'table', cellspacing=0, cellpadding=0, border=0)
            if outer.get('width'):
                table.set('width', '100%')
            return outer, table, inner
        width, align, est = self.box_width(s, avail, shrink)
        table = make('table', cellspacing=0, cellpadding=0, border=0)
        if width:
            table.set('width', width)
        if align:
            table.set('align', align)
        bg = color(s['background-color'])
        if bg:
            table.set('bgcolor', bg)
        return table, table, est

    def items(self, el):
        out = []
        if el.text and el.text.strip():
            out.append(Item(None, self.style(el), el.text))
        for child in el:
            if isinstance(child.tag, str):
                cs = self.style(child)
                if self.visible(child, cs):
                    if cs['display'] == 'contents' or child.tag in TRANSPARENT:
                        out += self.items(child)
                    else:
                        out.append(Item(child, cs))
            if child.tail and child.tail.strip():
                out.append(Item(None, self.style(el), child.tail))
        return out

    def gap(self, s, prop, avail):
        return round(px(s[prop], s.font_size, avail) or 0)

    def fill_cell(self, td, item, container, avail, shrink=False):
        """Write the content of a flex or grid item into a table cell."""
        if item.el is None:
            holder, _ = self.apply_text(td, text_ctx(container), self.cell_ctx())
            add_text(holder, transform(collapse(item.text).strip(), item.style))
            return
        el, s = item.el, item.style
        if s['display'] not in LAYOUT_DISPLAYS and el.tag in CELL_MERGE:
            bg = color(s['background-color'])
            if bg:
                td.set('bgcolor', bg)
            holder = td
            pad, border = self.padding(s, avail), self.border(s)
            if pad or border:
                # height=100% so border and background fill the stretched cell
                inner = sub(td, 'table', width='100%', height='100%', cellspacing=0,
                            cellpadding=pad, border=border)
                if border and color(s['border-color']):
                    inner.set('bordercolor', color(s['border-color']))
                holder = sub(sub(inner, 'tr'), 'td', valign='top')
                avail -= 2 * (pad + border)
            holder, ctx = self.apply_text(holder, text_ctx(s), self.cell_ctx())
            self.emit_children(el, holder, avail, ctx, (s['white-space'] or '').startswith('pre'))
        else:
            holder, ctx = self.apply_text(td, text_ctx(container), self.cell_ctx())
            self.emit(el, holder, avail, ctx, shrink=shrink)

    def flex(self, el, s, avail, shrink=False):
        root, table, cavail = self.frame(s, avail, shrink or s['display'] == 'inline-flex')
        items = self.items(el)
        direction = s['flex-direction'] or 'row'
        if direction.endswith('reverse'):
            items.reverse()

        if direction.startswith('column'):
            table.set('cellspacing', str(self.gap(s, 'row-gap', cavail)))
            align = {'center': 'center', 'flex-end': 'right', 'end': 'right'}.get(s['align-items'])
            for item in items:
                td = sub(sub(table, 'tr'), 'td', valign='top')
                self.fill_cell(td, item, s, cavail)
                if align:
                    td.set('align', align)
            return root

        gap = self.gap(s, 'column-gap', cavail)
        if s['flex-wrap'] == 'wrap' and all(self.inline_item(i) for i in items):
            self.inline_flow(table, items, s, cavail, gap)
            return root
        lines = [items]
        if s['flex-wrap'] in ('wrap', 'wrap-reverse') or self.overflows(items, cavail, gap):
            # Carousels (sliders) are rows wider than the screen that scroll
            # with JavaScript; a legacy browser shows their items wrapped instead
            lines = self.flex_lines(items, cavail, gap)
        if len(lines) == 1:
            self.flex_row(table, items, s, cavail, gap)
        else:
            # One table per line, so the column widths are independent
            row_gap = self.gap(s, 'row-gap', cavail)
            for i, line in enumerate(lines):
                if i and row_gap:
                    sub(sub(table, 'tr'), 'td', height=str(row_gap))
                td = sub(sub(table, 'tr'), 'td')
                row = sub(td, 'table', width='100%', cellspacing=0, cellpadding=0, border=0)
                self.flex_row(row, line, s, cavail, gap)
        return root

    def inline_item(self, item):
        """Whether a flex item is just text (names, tags, links) without a box."""
        if item.el is None:
            return True
        st = item.style
        if (self.flex_basis(st)[0] or length(st['width'], st.font_size) or color(st['background-color'])
                or self.border(st) or st['display'] in LAYOUT_DISPLAYS):
            return False
        for child in item.el.iterdescendants():
            if isinstance(child.tag, str) and self.style(child)['display'] in BLOCK_DISPLAYS | LAYOUT_DISPLAYS:
                return False
        return True

    def inline_flow(self, table, items, s, avail, gap):
        """A wrapping row of text items (lists of names or tags) as running
        text: the browser wraps it like the original, without guessing widths."""
        td = sub(sub(table, 'tr'), 'td')
        holder, ctx = self.apply_text(td, text_ctx(s), self.cell_ctx())
        saved, self.out_align = self.out_align, ctx['align']
        previous = None
        for item in items:
            if previous is not None:
                space = gap + self.margin(previous, 'right', avail) + self.margin(item, 'left', avail)
                add_text(holder, NBSP * max(0, round(space / 4) - 1) + ' ')
            previous = item
            if item.el is None:
                add_text(holder, transform(collapse(item.text).strip(), item.style))
            elif item.el.tag in CELL_MERGE:
                inner, ictx = self.apply_text(make('span'), text_ctx(item.style), ctx)
                self.emit_children(item.el, inner, avail, ictx)
                if not inner.attrib:  # nothing to set: no extra <span>
                    add_text(holder, inner.text)
                    for child in list(inner):
                        holder.append(child)
                else:
                    holder.append(inner)
            else:
                self.emit(item.el, holder, avail, ctx)
        self.out_align = saved

    def flex_basis(self, s):
        basis = s['flex-basis'] or 'auto'
        size = None if basis in ('auto', 'content') else length(basis, s.font_size)
        if size and size[1] == 0:
            size = None
        if size is None:
            size = length(s['width'], s.font_size)
        try:
            grow = float(s['flex-grow'] or 0)
        except ValueError:
            grow = 0.0
        return size, grow

    def item_width(self, item, avail):
        """Estimated width of a flex item in pixels including its horizontal
        margins, or None if unknown.

        Uses width or flex-basis; for short texts (menu links, tags), the
        width is estimated from the number of characters.
        """
        width = self.content_width(item, avail)
        if width is None:
            return None
        return width + self.margin(item, 'left', avail) + self.margin(item, 'right', avail)

    def content_width(self, item, avail):
        if item.el is None:
            return None
        size = self.flex_basis(item.style)[0]
        if size is not None:
            return size[1] if size[0] == 'px' else size[1] * avail / 100
        exact = length(item.style['width'], item.style.font_size)
        inner = self.fixed_width(item.style, avail) or self.wrapped_width(item.el, avail)
        if inner is not None:
            if exact and exact[0] == 'px':
                return inner
            # min-width is only a lower bound: rows of icons and names or
            # code blocks cannot wrap
            return max(inner, self.min_content(item.el))
        text = collapse(self.text_of(item)).strip()
        if not text or len(text) > SHORT_TEXT:
            return None
        return text_width(text, item.style.font_size)

    def wrapped_width(self, el, avail, depth=4):
        """Pixel width of the only child, e.g. a card with a fixed width in an <li>."""
        children = [c for c in el if isinstance(c.tag, str) and self.visible(c, self.style(c))]
        if depth == 0 or len(children) != 1 or (el.text or '').strip() or (children[0].tail or '').strip():
            return None
        child = children[0]
        return self.fixed_width(self.style(child), avail) or self.wrapped_width(child, avail, depth - 1)

    def min_content(self, el, depth=6):
        """Rough minimum width of an element: what cannot wrap inside it."""
        s = self.style(el)
        if depth == 0 or not self.visible(el, s):
            return 0
        if el.tag == 'img':
            try:
                return float(el.get('width', 0)) if s['width'] in (None, 'auto') else 0
            except ValueError:
                return 0
        if el.tag == 'pre' or (s['white-space'] or '').startswith('pre'):
            lines = ''.join(el.itertext()).expandtabs(4).splitlines() or ['']
            return max(len(line) for line in lines) * s.font_size * 0.6
        if s['white-space'] == 'nowrap':
            return text_width(collapse(''.join(el.itertext())).strip(), s.font_size)
        words = collapse((el.text or '') + ' ' + ' '.join(c.tail or '' for c in el)).split()
        own = max((len(w) * s.font_size * 0.55 for w in words), default=0)
        children = [self.min_content(c, depth - 1) for c in el if isinstance(c.tag, str)]
        if s['display'] in ('flex', 'inline-flex') and not (s['flex-direction'] or 'row').startswith('column') \
                and s['flex-wrap'] not in ('wrap', 'wrap-reverse'):
            gap = px(s['column-gap'], s.font_size) or 0
            return sum(children) + gap * max(0, len(children) - 1)
        return max([own] + children)

    def fixed_width(self, s, avail):
        """A pixel width from width, or from max-width/min-width up to the container width."""
        size = length(s['width'], s.font_size)
        if size is not None:
            return size[1] if size[0] == 'px' else None
        for prop in ('max-width', 'min-width'):
            size = length(s[prop], s.font_size)
            if size and size[0] == 'px' and 0 < size[1] <= avail:
                return size[1]
        return None

    def overflows(self, items, avail, gap):
        """Are the items of a flex row clearly wider than the container?"""
        total = 0
        for item in items:
            w = self.item_width(item, avail)
            if w is None:
                return False
            total += w
        return len(items) > 1 and total + gap * (len(items) - 1) > avail * 1.1

    def flex_lines(self, items, avail, gap):
        """Distribute flex-wrap items over lines based on their estimated widths."""
        lines, used = [[]], 0
        for item in items:
            w = self.item_width(item, avail)
            if w is None:
                return [items]  # width unknown: everything on one line
            # Percentage widths usually already leave room for the gap,
            # e.g. calc(50% - 1rem), so the gap only counts for other widths
            size = self.flex_basis(item.style)[0]
            w = min(w, avail)
            spacing = gap if lines[-1] and (size is None or size[0] == 'px') else 0
            if lines[-1] and used + spacing + w > avail + 0.5:
                lines.append([])
                used, spacing = 0, 0
            used += spacing + w
            lines[-1].append(item)
        return lines

    def flex_row(self, table, line, s, avail, gap):
        tr = sub(table, 'tr')
        sizes = [self.flex_basis(i.style) if i.el is not None else (None, 0.0) for i in line]

        def size_px(size):
            if size is None:
                return 0
            return min(size[1] if size[0] == 'px' else size[1] * avail / 100, avail)

        base = sum(size_px(size) for size, _ in sizes)
        free = max(0.0, avail - base - gap * (len(line) - 1))
        total_grow = sum(g for _, g in sizes)
        used_pct = sum(size_px(size) for size, g in sizes if not g) * 100 / max(avail, 1)

        cells = []
        flexible = False  # does any cell take up the free space?
        for item, (size, grow) in zip(line, sizes):
            width, nowrap = None, False
            if grow > 0:
                inner = max(1.0, avail - gap * (len(line) - 1))
                width = pct((size_px(size) + free * grow / total_grow) * 100 / inner)
                flexible = True
            elif size:
                if size[0] == 'px' and size[1] > avail:
                    width = '100%'  # wider than the container (e.g. a slide sized by JavaScript)
                else:
                    width = str(round(size[1])) if size[0] == 'px' else pct(size[1])
            elif len(collapse(self.text_of(item)).strip()) <= SHORT_TEXT:
                # Short labels stay on one line if they fit; not images, whose
                # size is unknown
                text = collapse(self.text_of(item)).strip()
                estimate = text_width(text, item.style.font_size)
                nowrap = ((item.el is None or next(item.el.iter('img'), None) is None)
                          and estimate <= avail / len(line))
            else:
                flexible = True  # long text: the browser distributes the space
            cells.append((item, width, nowrap, grow))

        justify = s['justify-content'] or 'normal'
        n = len(cells)
        if flexible or table.get('width') is None or used_pct >= 99:
            pattern = [False] * n  # no free space to distribute
        elif justify == 'center':
            pattern = [True] + [False] * n + [True]
        elif justify in ('flex-end', 'end', 'right'):
            pattern = [True] + [False] * n
        elif justify == 'space-between' and n > 1:
            pattern = [False] + [True, False] * (n - 1)
        elif justify in ('space-around', 'space-evenly'):
            pattern = [True] + [False, True] * n
        else:
            pattern = [False] * n + [True]
        spacers = pattern.count(True)
        spacer_width = max(0.0, 100 - used_pct) / spacers if spacers else 0

        valign_default = VALIGN.get(s['align-items'], 'top')
        cells = iter(cells)
        previous = None
        for is_spacer in pattern:
            if is_spacer:
                td = sub(tr, 'td')
                if spacer_width >= 1:
                    td.set('width', pct(spacer_width))
                continue
            item, width, nowrap, grow = next(cells)
            if previous is not None:
                # Horizontal margins between items add to the gap; not next
                # to empty items (icons drawn by CSS, which are left out)
                margins = 0
                if self.has_content(previous) and self.has_content(item):
                    margins = self.margin(previous, 'right', avail) + self.margin(item, 'left', avail)
                space = round(gap + margins)
                if space > 0:
                    # A cell instead of cellspacing, which would also add the gap
                    # above, below and at the edges. Spaces keep it from collapsing
                    # next to a spacer cell with width=100%.
                    sub(tr, 'td', width=str(space)).text = NBSP * max(1, round(space / 4))
            previous = item
            valign = valign_default
            if item.el is not None and item.style['align-self'] not in ('auto', None):
                valign = VALIGN.get(item.style['align-self'], 'top')
            td = sub(tr, 'td', valign=valign)
            if width:
                td.set('width', width)
            if nowrap:
                td.set('nowrap', 'nowrap')
            cell_avail = avail * float(width[:-1]) / 100 if width and width.endswith('%') else (
                float(width) if width else avail)
            self.fill_cell(td, item, s, cell_avail, shrink=not width and not grow)

    def has_content(self, item):
        return bool(self.text_of(item).strip()) or (
            item.el is not None and next(item.el.iter(*CONTENT_TAGS), None) is not None)

    @staticmethod
    def margin(item, side, avail):
        """A positive horizontal margin of a flex item in pixels (else 0)."""
        if item.el is None:
            return 0
        value = px(item.style['margin-' + side], item.style.font_size, avail)
        return value if value and 0 < value < avail / 4 else 0

    def text_of(self, item):
        if item.el is None:
            return item.text
        return ''.join(item.el.itertext())

    def fit_tracks(self, tracks, items, avail, gap):
        """Fewer columns when the items cannot fit, e.g. a scrolling row of cards.

        Only for auto-placed items in equal columns.
        """
        if len(tracks) < 2 or any(t != tracks[0] for t in tracks):
            return tracks
        for item in items:
            if item.el is not None and any(
                    not (item.style[p] or 'auto').startswith(('auto', 'span'))
                    for p in ('grid-column-start', 'grid-column-end', 'grid-row-start')):
                return tracks  # placed on explicit lines
        t = tracks[0]
        track = t.get('px') or (t['value'] * avail / 100 if t['kind'] == '%' else 0) or t.get('min') or 0
        # Percentages of grid items refer to their column, not the container
        hints = [self.item_width(i, avail) for i in items
                 if i.el is not None and (length(i.style['width'], i.style.font_size) or ('px',))[0] != '%']
        hints = [h for h in hints if h]
        widest = max([track] + hints)
        if not widest or widest * len(tracks) + gap * (len(tracks) - 1) <= avail * 1.1:
            return tracks
        k = max(1, int((avail + gap) // (widest + gap)))
        return [{'kind': 'fr', 'value': 1.0}] * k

    def grid(self, el, s, avail, shrink=False):
        root, table, cavail = self.frame(s, avail, shrink or s['display'] == 'inline-grid')
        column_gap = self.gap(s, 'column-gap', cavail)
        table.set('cellspacing', str(column_gap or self.gap(s, 'row-gap', cavail)))
        template = s['grid-template-columns']
        items = self.items(el)
        if ('column' in (s['grid-auto-flow'] or '') and template in (None, 'none')
                and s['grid-template-rows'] in (None, 'none') and items):
            # Without rows, column flow puts every item in a column of its own
            template = 'repeat(%d, %s)' % (len(items), s['grid-auto-columns'] or '1fr')
            if template.endswith('auto)'):
                template = 'repeat(%d, 1fr)' % len(items)
        tracks = parse_tracks(template, cavail, column_gap)
        areas = parse_areas(s['grid-template-areas'])
        if not areas:
            tracks = self.fit_tracks(tracks, items, cavail, column_gap)
        ncols = max(len(tracks), max((len(r) for r in areas), default=0), 1)
        placed, ncols = place_items(items, ncols, areas, line_names(template, cavail, column_gap))
        tracks += [{'kind': 'auto'}] * (ncols - len(tracks))
        widths = track_widths(tracks, cavail, column_gap)

        # Items placed on top of each other (e.g. on the same named lines)
        # share the cell of the first one
        start, covered = {}, {}
        for item, r, c, rs, cs in placed:
            if (r, c) in covered:
                start[covered[(r, c)]][0].append(item)
                continue
            start[(r, c)] = ([item], rs, cs)
            for i in range(rs):
                for j in range(cs):
                    covered.setdefault((r + i, c + j), (r, c))
        nrows = max((r + rs for _, r, _, rs, _ in placed), default=0)
        valign_default = VALIGN.get(s['align-items'], 'top')
        if self.side_columns(start, nrows):
            self.grid_columns(table, start, ncols, widths, s, cavail, column_gap, valign_default)
            return root

        for r in range(nrows):
            tr = sub(table, 'tr')
            for c in range(ncols):
                if (r, c) in start:
                    group, rs, cs = start[(r, c)]
                    item = group[0]
                    td = sub(tr, 'td', valign=valign_default)
                    if item.el is not None and item.style['align-self'] not in ('auto', None):
                        td.set('valign', VALIGN.get(item.style['align-self'], 'top'))
                    if cs > 1:
                        td.set('colspan', str(cs))
                    if rs > 1:
                        td.set('rowspan', str(rs))
                    width, est = span_width(widths[c:c + cs], cavail, column_gap)
                    if width:
                        td.set('width', width)
                    if all(m.el is not None and m.style['white-space'] == 'nowrap' for m in group):
                        td.set('nowrap', 'nowrap')
                    for i, member in enumerate(group):
                        if i:
                            sub(td, 'br')
                        self.fill_cell(td, member, s, est)
                elif (r, c) not in covered:
                    td = sub(tr, 'td')
                    width, _ = span_width(widths[c:c + 1], cavail, column_gap)
                    if width:
                        td.set('width', width)
        return root

    @staticmethod
    def side_columns(start, nrows):
        """Whether the grid is a few columns side by side: an icon or a box
        that spans all rows next to items stacked in the other columns
        (`"icon content" "icon stats"`).

        As table rows, the stacked items would be pulled apart when the
        spanning box is taller than they are.
        """
        cells = list(start.values())
        return (nrows > 1 and all(cs == 1 for _, _, cs in cells)
                and any(rs == nrows for _, rs, _ in cells)
                and all(rs in (1, nrows) for _, rs, _ in cells))

    def grid_columns(self, table, start, ncols, widths, s, cavail, gap, valign):
        """One row with a cell per column; stacked items go below each other."""
        tr = sub(table, 'tr')
        for c in range(ncols):
            column = [(r, group) for (r, cc), (group, _, _) in sorted(start.items()) if cc == c]
            td = sub(tr, 'td', valign=valign)
            width, est = span_width(widths[c:c + 1], cavail, gap)
            if width:
                td.set('width', width)
            if not column:
                continue
            first = column[0][1][0]
            if len(column) == 1 and first.el is not None and first.style['align-self'] not in ('auto', None):
                td.set('valign', VALIGN.get(first.style['align-self'], 'top'))
            if len(column) > 1:
                td.set('valign', 'top')
            nowrap = len(column) == 1 and all(
                m.el is not None and m.style['white-space'] == 'nowrap' for m in column[0][1])
            if nowrap:
                td.set('nowrap', 'nowrap')
            for i, (_, group) in enumerate(column):
                cell = td
                if len(column) > 1:
                    inner = sub(td, 'table', width='100%', cellspacing=0, cellpadding=0)
                    cell = sub(sub(inner, 'tr'), 'td')
                for j, member in enumerate(group):
                    if j:
                        sub(cell, 'br')
                    self.fill_cell(cell, member, s, est)


# -- Grid helpers -------------------------------------------------------------

def parse_tracks(value, avail, gap):
    """Translate grid-template-columns into a list of track definitions."""
    if not value or value == 'none':
        return []
    out = []
    for t in tokens(value):
        if t.type == '[] block':
            continue  # line names
        if t.type == 'function' and t.lower_name == 'repeat':
            groups = split_commas(t.arguments)
            if len(groups) < 2 or not groups[0]:
                continue
            inner = parse_tracks(groups[1], avail, gap)
            count = groups[0][0]
            if count.type == 'number':
                out += inner * int(count.value)
            elif inner:  # auto-fill / auto-fit
                min_width = sum(t.get('min') or t.get('px') or 0 for t in inner)
                n = int((avail + gap) // (min_width + gap)) if min_width else 1
                out += inner * max(1, n)
            continue
        out.append(parse_track(t))
    return out


def parse_track(t):
    if t.type == 'dimension' and t.lower_unit == 'fr':
        return {'kind': 'fr', 'value': float(t.value)}
    if t.type == 'percentage':
        return {'kind': '%', 'value': float(t.value)}
    if t.type == 'function' and t.lower_name == 'minmax':
        groups = split_commas(t.arguments)
        if len(groups) == 2 and groups[0] and groups[1]:
            track = parse_track(groups[1][0])
            low = px(groups[0][0])
            if low:
                track['min'] = low
            return track
    if t.type in ('dimension', 'number'):
        n = px(t)
        if n is not None:
            return {'kind': 'px', 'px': n}
    if t.type == 'function' and t.lower_name in MATH_FUNCTIONS:
        size = length(t)
        if size:
            return {'kind': '%', 'value': size[1]} if size[0] == '%' else {'kind': 'px', 'px': size[1]}
    return {'kind': 'auto'}


def track_widths(tracks, avail, gap):
    """Column widths as ('px', n), ('%', n) or None."""
    usable = max(1.0, avail - gap * (len(tracks) - 1))
    fixed_px = sum(t['px'] for t in tracks if t['kind'] == 'px')
    fixed_pct = sum(t['value'] for t in tracks if t['kind'] == '%')
    total_fr = sum(t['value'] for t in tracks if t['kind'] == 'fr')
    rest = max(0.0, 100 - fixed_pct - fixed_px * 100 / usable)
    out = []
    for t in tracks:
        if t['kind'] == 'fr':
            out.append(('%', rest * t['value'] / total_fr))
        elif t['kind'] == '%':
            out.append(('%', t['value']))
        elif t['kind'] == 'px':
            out.append(('px', t['px']))
        else:
            out.append(None)
    return out


def span_width(widths, avail, gap):
    """Width of a cell spanning several columns: attribute value and estimate in px."""
    if widths and all(w and w[0] == '%' for w in widths):
        total = sum(w[1] for w in widths)
        return pct(total), avail * total / 100
    if widths and all(w and w[0] == 'px' for w in widths):
        total = sum(w[1] for w in widths) + gap * (len(widths) - 1)
        return str(round(total)), total
    return None, avail


def parse_areas(value):
    if not value or value == 'none':
        return []
    return [t.value.split() for t in tokens(value) if t.type == 'string']


def area_rects(areas):
    rects = {}
    for r, row in enumerate(areas):
        for c, name in enumerate(row):
            if set(name) == {'.'}:
                continue
            r0, c0, r1, c1 = rects.get(name, (r, c, r + 1, c + 1))
            rects[name] = (min(r0, r), min(c0, c), max(r1, r + 1), max(c1, c + 1))
    return rects


def parse_line(value):
    value = (value or 'auto').strip()
    if value == 'auto' or not value:
        return None
    p = value.split()
    if p[0] == 'span':
        return ('span', int(p[1]) if len(p) > 1 and p[1].isdigit() else 1)
    try:
        return ('line', int(p[0]))
    except ValueError:
        return ('name', p[0])


def line_names(value, avail, gap):
    """Named grid lines of a track list: {name: 0-based line}."""
    names, line = {}, 0
    for t in tokens(value or ''):
        if t.type == '[] block':
            for name in t.content:
                if name.type == 'ident':
                    names.setdefault(name.value, line)
        elif t.type != 'whitespace':
            line += len(parse_tracks(tinycss2.serialize([t]), avail, gap))
    return names


def line_index(line, n, rects, axis, is_start, names=None):
    kind, value = line
    if kind == 'line':
        return value - 1 if value > 0 else max(0, n + 1 + value)
    if names:
        # `grid-column: content` means the lines content-start / content-end
        for name in (value, value + ('-start' if is_start else '-end')):
            if name in names:
                return names[name]
    name = value
    if name.endswith('-start'):
        name, is_start = name[:-6], True
    elif name.endswith('-end'):
        name, is_start = name[:-4], False
    rect = rects.get(name)
    if rect is None:
        return None
    return rect[axis] if is_start else rect[axis + 2]


def resolve_axis(start, end, n, rects, axis, names=None):
    """Start (0-based, or None for automatic) and span along one axis."""
    s, e = parse_line(start), parse_line(end)
    si = line_index(s, n, rects, axis, True, names) if s and s[0] != 'span' else None
    ei = line_index(e, n, rects, axis, False, names) if e and e[0] != 'span' else None
    span = s[1] if s and s[0] == 'span' else (e[1] if e and e[0] == 'span' else 1)
    if si is not None and ei is not None:
        if ei < si:
            si, ei = ei, si
        return si, max(1, ei - si)
    if si is not None:
        return si, span
    if ei is not None:
        return max(0, ei - span), span
    return None, span


def place_items(items, ncols, areas, col_names=None):
    """Place grid items in a grid (simplified auto-placement algorithm)."""
    rects = area_rects(areas)
    nrows = len(areas)
    specs = []
    for item in items:
        s = item.style
        if item.el is None:
            specs.append((item, (None, 1), (None, 1)))
            continue
        row = resolve_axis(s['grid-row-start'], s['grid-row-end'], nrows, rects, 0)
        col = resolve_axis(s['grid-column-start'], s['grid-column-end'], ncols, rects, 1, col_names)
        specs.append((item, row, col))
    for _, _, (c, cs) in specs:
        if c is not None:
            ncols = max(ncols, c + cs)

    occupied = set()
    placed = []

    def free(r, c, rs, cs):
        return c + cs <= ncols and all((r + i, c + j) not in occupied
                                       for i in range(rs) for j in range(cs))

    def put(item, r, c, rs, cs):
        occupied.update((r + i, c + j) for i in range(rs) for j in range(cs))
        placed.append((item, r, c, rs, cs))

    for item, (r, rs), (c, cs) in specs:
        if r is not None and c is not None:
            put(item, r, c, rs, cs)
    for item, (r, rs), (c, cs) in specs:
        if r is not None and c is None:
            cs = min(cs, ncols)
            c = next((c for c in range(ncols - cs + 1) if free(r, c, rs, cs)), 0)
            put(item, r, c, rs, cs)
    cur_r, cur_c = 0, 0
    for item, (r, rs), (c, cs) in specs:
        if r is not None:
            continue
        if c is not None:
            if c < cur_c:
                cur_r += 1
            while not free(cur_r, c, rs, cs):
                cur_r += 1
            put(item, cur_r, c, rs, cs)
            cur_c = c + cs
            continue
        cs = min(cs, ncols)
        while True:
            if cur_c + cs > ncols:
                cur_r, cur_c = cur_r + 1, 0
                continue
            if free(cur_r, cur_c, rs, cs):
                put(item, cur_r, cur_c, rs, cs)
                cur_c += cs
                break
            cur_c += 1
    placed.sort(key=lambda p: (p[1], p[2]))
    return placed, ncols


# -- Public interface ---------------------------------------------------------

def _newlines(node):
    """Line breaks between table rows, so the output stays readable."""
    for el in node.iter('table', 'tr'):
        if el.tail is None or not el.tail.strip():
            el.tail = '\n' + (el.tail or '').lstrip('\n')
        if el.tag == 'table' and len(el) and not el.text:
            el.text = '\n'


# Void elements that are new in HTML5. libxml2's HTML parser does not know
# they are empty and nests the following content inside them.
HTML5_VOID = ('source', 'track', 'wbr', 'embed', 'param', 'keygen')


def parse(html):
    """Parse HTML and move content wrongly nested in HTML5 void elements back out.

    Without this, the <img> in <picture><source><img></picture> would end up
    inside <source> and be dropped with it.
    """
    doc = lxml.html.document_fromstring(html)
    for el in list(doc.iter(*HTML5_VOID)):
        children = list(el)
        if not children and not el.text:
            continue
        parent = el.getparent()
        tail, el.tail, el.text = el.tail, el.text, None
        index = parent.index(el)
        for offset, child in enumerate(children, 1):
            parent.insert(index + offset, child)
        if children:
            children[-1].tail = (children[-1].tail or '') + (tail or '')
        else:
            el.tail = (el.tail or '') + (tail or '')
    return doc


# Elements that show something without containing text
CONTENT_TAGS = {'img', 'input', 'select', 'textarea', 'button', 'hr', 'object', 'embed', 'applet'}
PRUNABLE = {'div', 'span', 'table', 'font', 'b', 'i', 'u', 'a', 'p', 'center', 'small', 'big'}


def _prune(node):
    """Remove empty boxes, e.g. icons drawn with icon fonts or ::before.

    They would only leave blank lines and empty table cells behind.
    """
    if node is None:
        return
    for el in reversed(list(node.iter(*PRUNABLE))):
        if el.getparent() is None or el.get('bgcolor') or el.get('id') or el.get('name'):
            continue
        text = ''.join(el.itertext())
        if text.replace(NBSP, ' ').strip() or any(True for _ in el.iter(*CONTENT_TAGS)):
            continue
        parent, prev = el.getparent(), el.getprevious()
        # Keep a &nbsp; that the page uses to fill an otherwise empty cell
        tail = (NBSP if NBSP in text else '') + (el.tail or '')
        if tail:
            if prev is not None:
                prev.tail = (prev.tail or '') + tail
            else:
                parent.text = (parent.text or '') + tail
        parent.remove(el)


def _defaults(node):
    """Drop table attributes that only repeat what browsers do anyway.

    - border="0": a table without border attribute has no border.
    - valign="middle": the default for table cells.
    - valign in a row with a single cell: the cell alone sets the row
      height, so there is no free space to align in. Only when nothing
      else can make the row taller (height, rowspan).
    """
    for font in list(node.iter('font')):
        if not font.attrib:  # a <font> of the page whose font is unchanged
            _unwrap(font)
    for table in node.iter('table'):
        if table.get('border') == '0':
            del table.attrib['border']
        rows = [tr for tr in table.iter('tr') if _owner(tr) is table]
        cells = [td for tr in rows for td in tr if td.tag in ('td', 'th')]
        fixed = (_has_height(table) or any(_has_height(el) for el in rows + cells)
                 or any(td.get('rowspan') for td in cells))
        for tr in rows:
            row = [td for td in tr if td.tag in ('td', 'th')]
            for td in row:
                valign = td.get('valign')
                if valign is None or tr.get('valign'):
                    continue
                if valign == 'middle' or (len(row) == 1 and not fixed
                                          and valign in ('top', 'bottom')):
                    del td.attrib['valign']


def _unwrap(el):
    """Replace an element by its content."""
    parent = el.getparent()
    index = parent.index(el)
    if el.text:
        prev = el.getprevious()
        if prev is not None:
            prev.tail = (prev.tail or '') + el.text
        else:
            parent.text = (parent.text or '') + el.text
    children = list(el)
    for offset, child in enumerate(children):
        parent.insert(index + offset, child)
    last = children[-1] if children else el.getprevious()
    if el.tail:
        if last is not None:
            last.tail = (last.tail or '') + el.tail
        else:
            parent.text = (parent.text or '') + el.tail
    parent.remove(el)


def _owner(el):
    """The table that a row belongs to (not one nested in its cells)."""
    for parent in el.iterancestors('table'):
        return parent


def _has_height(el):
    return el.get('height') is not None or 'height' in (el.get('style') or '')


def convert(html: Union[str, bytes],
            viewport_width: int = DEFAULT_VIEWPORT_WIDTH,
            base_url: Optional[str] = None,
            load_stylesheet: Optional[Callable[[str], Optional[str]]] = None) -> str:
    """Convert a modern HTML page into HTML 4.01 with a table layout.

    The CSS of the page (``<style>``, ``<link rel="stylesheet">``,
    ``@import`` and ``style`` attributes) is resolved per element, and the
    layout is rebuilt with tables, ``<font>`` tags and HTML attributes. The
    result contains no JavaScript and only minimal inline styles.

    Args:
        html: The page as text or bytes. Bytes are decoded by lxml, which
            honours a ``<meta charset>`` in the document.
        viewport_width: Assumed screen width in pixels. It decides which
            media queries apply and is used to estimate widths, e.g. for
            ``auto-fill`` grids or wrapping flex rows.
        base_url: If given, relative links and image URLs are made absolute
            against it (``<base href>`` in the page is honoured).
        load_stylesheet: Callback that returns the CSS text for the URL of
            a ``<link>`` or ``@import``, or ``None`` if it is not available.
            Without it, only inline ``<style>`` blocks are used. See
            :func:`css2table.file_loader` for a loader that reads local files.

    Returns:
        The converted page as a string, starting with the HTML 4.01
        Transitional doctype and declaring ``charset=utf-8``. Use
        :func:`css2table.encode` to encode it for another character set.

    Example::

        from css2table import convert
        html4 = convert('<div style="display:flex"><p>a</p><p>b</p></div>')
    """
    doc = parse(html)
    if base_url:
        doc.make_links_absolute(base_url, resolve_base_href=True)
    out = Converter(doc, viewport_width, load_stylesheet).build()
    _prune(out.find('body'))
    _defaults(out)
    _newlines(out)
    result = lxml.html.tostring(out, doctype=DOCTYPE, encoding='unicode', method='html')
    meta = '<meta http-equiv="Content-Type" content="text/html; charset=utf-8">'
    return result.replace('<head>', '<head>\n' + meta, 1)
