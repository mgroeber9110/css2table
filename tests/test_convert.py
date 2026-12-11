import lxml.html
import pytest

from css2table import convert
from css2table.cascade import StyleResolver, quirks_mode
from css2table.values import color, font_face, length, media_matches


def page(css, body):
    return f'<html><head><style>{css}</style></head><body>{body}</body></html>'


def parse(html, **kwargs):
    return lxml.html.document_fromstring(convert(html, **kwargs))


def styles(css, body, width=800):
    doc = lxml.html.document_fromstring(page(css, body))
    return doc, StyleResolver(doc, width)


# -- Cascade ------------------------------------------------------------------

def test_specificity_and_order():
    doc, r = styles('#x { color: red } p.a { color: blue } p { color: green }',
                    '<p id="x" class="a">t</p><p class="a">u</p>')
    first, second = doc.findall('.//p')
    assert r.style(first)['color'] == 'red'
    assert r.style(second)['color'] == 'blue'


def test_important_beats_inline_style():
    doc, r = styles('p { color: red !important } p { font-size: 20px }',
                    '<p style="color: blue; font-size: 10px">t</p>')
    s = r.style(doc.find('.//p'))
    assert s['color'] == 'red'
    assert s.font_size == 10


def test_inheritance_and_em():
    doc, r = styles('body { font-size: 20px; color: #333 } h1 { font-size: 2em }',
                    '<div><h1>t</h1></div>')
    s = r.style(doc.find('.//h1'))
    assert s.font_size == 40
    assert s['color'] == '#333'


def test_custom_properties():
    doc, r = styles(':root { --gap: 12px; --c: #f00 } .g { gap: var(--gap); color: var(--c, blue) }'
                    ' .h { color: var(--missing, green) }',
                    '<div class="g">t</div><div class="h">u</div>')
    g, h = doc.findall('.//div')
    assert r.style(g)['column-gap'] == '12px'
    assert r.style(g)['color'] == '#f00'
    assert r.style(h)['color'] == 'green'


def test_media_queries():
    assert media_matches('(min-width: 768px)', 800)
    assert not media_matches('(min-width: 1024px)', 800)
    assert media_matches('screen and (max-width: 900px)', 800)
    assert not media_matches('print', 800)
    assert media_matches('(width >= 600px)', 800)
    doc, r = styles('.a { color: red } @media (min-width: 1200px) { .a { color: blue } }',
                    '<p class="a">t</p>')
    assert r.style(doc.find('.//p'))['color'] == 'red'


def test_revert_and_all():
    doc, r = styles('*:where(:not(html)) { all: unset; display: revert } h1 { font-size: 30px }',
                    '<div><h1>t</h1><span>u</span></div>')
    div, h1, span = doc.find('.//div'), doc.find('.//h1'), doc.find('.//span')
    assert r.style(div)['display'] == 'block'
    assert r.style(span)['display'] == 'inline'
    assert r.style(h1)['display'] == 'block'
    assert r.style(h1).font_size == 30
    assert r.style(h1)['font-weight'] == 'normal'  # reset by `all: unset`


@pytest.mark.parametrize('value, expected', [
    ('calc(50% - 1.44rem/2)', ('%', 50.0)),
    ('calc((100% - 20px) / 4)', ('%', 25.0)),
    ('calc(100px + 2em)', ('px', 132.0)),
    ('calc(2 * 10px)', ('px', 20.0)),
    ('min(300px, 600px)', ('px', 300.0)),
    ('min(100%, 600px)', ('%', 100.0)),
    ('clamp(10px, 50px, 30px)', ('px', 30.0)),
    ('calc(10px +)', None),
])
def test_math_functions(value, expected):
    assert length(value) == expected


def test_flex_wrap_with_calc_widths():
    teasers = ''.join(f'<div class="t">{i}</div>' for i in range(4))
    doc = parse(page('.f { display: flex; flex-wrap: wrap; gap: 1.44rem } .t { width: calc(50% - 1.44rem/2) }',
                     f'<div class="f">{teasers}</div>'))
    lines = doc.find('.//table').findall('tr/td/table')
    assert [len(line.findall('tr/td[@valign]')) for line in lines] == [2, 2]  # plus gap cells
    assert lines[0].find('tr/td').get('width') == '50%'


def test_values():
    assert color('rgb(255, 0, 0)') == '#ff0000'
    assert color('rgba(0, 0, 0, 0.5)') == '#808080'
    assert color('transparent') is None
    assert font_face('Inter, system-ui, sans-serif') == 'Arial, Helvetica'
    # web fonts are dropped, known fonts kept, at most two names
    assert font_face('"Source Sans VF", Verdana, Arial, sans-serif') == 'Verdana, Arial'
    assert font_face('Iowan Old Style, Palatino Linotype, P052') == 'Palatino Linotype'
    assert font_face('ui-monospace, SFMono-Regular, monospace') == 'Courier New, Courier'
    assert font_face('font, font Fallback') is None


# -- General output -------------------------------------------------------------

def test_output_is_html4_without_scripts_and_classes():
    html = page('.x { color: red }',
                '<header class="x" onclick="f()">a</header><script>alert(1)</script>'
                '<iframe src="x"></iframe><main data-foo="1">b</main>')
    out = convert(html)
    assert out.startswith('<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN"')
    for forbidden in ('<script', '<iframe', '<header', '<main', 'class=', 'onclick', 'data-foo'):
        assert forbidden not in out


def test_images_in_picture_are_kept():
    out = parse(page('', '<picture><source type="image/webp" srcset="a.webp 400w">'
                         '<img src="a.jpg" alt="Photo" width="400"></picture><p>after</p>'))
    img = out.find('.//img')
    assert img is not None
    assert (img.get('src'), img.get('alt'), img.get('width')) == ('a.jpg', 'Photo', '400')
    assert out.find('.//source') is None
    assert 'after' in out.find('.//body').text_content()


@pytest.mark.parametrize('srcset, expected', [
    ('s.jpg 320w, m.jpg 768w, l.jpg 1920w', 'm.jpg'),
    ('l.jpg 1920w, xl.jpg 3000w', 'l.jpg'),
    ('a.jpg 2x, b.jpg 1x', 'b.jpg'),
])
def test_image_without_src_uses_srcset(srcset, expected):
    out = parse(page('', f'<img srcset="{srcset}" alt="x">'))
    assert out.find('.//img').get('src') == expected


def test_hidden_and_fixed_elements_are_dropped():
    out = convert(page('.cookie { position: fixed; bottom: 0 } .no { display: none }',
                       '<div class="cookie">Cookie</div><p class="no">gone</p><p hidden>also</p><p>here</p>'))
    assert 'Cookie' not in out and 'gone' not in out and 'also' not in out
    assert 'here' in out


def test_fixed_header_stays_in_flow():
    out = convert(page('header { position: fixed; top: 0; width: 100% } .top { position: fixed; bottom: 2rem }'
                       ' .modal { position: fixed; inset: 0 }',
                       '<header>Logo</header><a class="top" href="#">Up</a><div class="modal">Dialog</div><p>Text</p>'))
    assert 'Logo' in out and 'Text' in out
    assert 'Up' not in out and 'Dialog' not in out


def test_offscreen_elements_are_dropped():
    css = ('.skip { position: absolute; left: -10000px } .menu { position: fixed; top: 0; left: -300px; width: 300px }'
           ' .slide { position: absolute; transform: translate(100%) } .sr { position: absolute; clip: rect(0 0 0 0) }'
           ' .fade { position: absolute; opacity: 0 }')
    body = ('<a class="skip" href="#c">Skip</a><div class="menu">Menu</div><div class="slide">Slide</div>'
            '<span class="sr">Hidden</span><span class="fade">Faded</span><p id="c">Content</p>')
    out = convert(page(css, body))
    for gone in ('Skip', 'Menu', 'Slide', 'Hidden', 'Faded'):
        assert gone not in out
    assert 'Content' in out


def test_colors_become_attributes_and_font_tags():
    doc = parse(page('body { background: #eee; color: #123456; font-family: Arial, sans-serif }'
                     ' .box { background-color: #ff0000; padding: 10px }',
                     '<div class="box">Text</div>'))
    body = doc.find('body')
    assert body.get('bgcolor') == '#eeeeee'
    assert body.get('text') == '#123456'
    table = doc.find('.//table')
    assert table.get('bgcolor') == '#ff0000'
    assert table.get('cellpadding') == '10'
    font = table.find('.//td/font')
    assert font.get('face') == 'Arial, Helvetica'
    assert font.get('color') == '#123456'


def test_centered_max_width_container():
    doc = parse(page('.c { max-width: 600px; margin: 0 auto; background: #fff }', '<div class="c">x</div>'))
    table = doc.find('.//table')
    assert table.get('width') == '600'
    assert table.get('align') == 'center'
    # wider than the screen: full width instead of fixed pixels
    doc = parse(page('.c { max-width: 1200px; margin: 0 auto; background: #fff }', '<div class="c">x</div>'))
    assert doc.find('.//table').get('width') == '100%'


# -- Flexbox --------------------------------------------------------------------

def test_flex_row_equal_columns():
    doc = parse(page('.f { display: flex; gap: 10px } .f > div { flex: 1 }',
                     '<div class="f"><div>a</div><div>b</div></div>'))
    table = doc.find('.//table')
    assert table.get('cellspacing') == '0'
    assert table.get('width') == '100%'
    cells = table.findall('tr/td')
    assert len(cells) == 3  # the gap is a cell of its own
    assert [c.get('width') for c in cells] == ['50%', '10', '50%']


def test_flex_sidebar_fixed_and_growing():
    doc = parse(page('.f { display: flex } .s { width: 200px } .m { flex: 1 }',
                     '<div class="f"><div class="s">side</div><div class="m">main</div></div>'))
    side, main = doc.findall('.//table/tr/td')
    assert side.get('width') == '200'
    assert main.get('width').endswith('%')


def test_flex_space_between_uses_spacer():
    doc = parse(page('.f { display: flex; justify-content: space-between; align-items: center }',
                     '<div class="f"><a href="/">Logo</a><a href="/x">Menu</a></div>'))
    cells = doc.findall('.//table/tr/td')
    assert len(cells) == 3
    assert cells[1].get('width') == '100%' and len(cells[1]) == 0
    assert cells[0].get('valign') is None  # middle is the default
    assert cells[0].get('nowrap') is not None


def test_default_attributes_are_omitted():
    doc = parse(page('.f { display: flex } .b { padding: 4px }',
                     '<div class="f"><div class="b">a</div><div>b<br>c</div></div>'))
    assert not doc.xpath('//table[@border="0"]')
    assert not doc.xpath('//td[@valign="middle"]')
    # Several cells in a row: valign="top" still matters
    assert [td.get('valign') for td in doc.find('.//table/tr')][:2] == ['top', 'top']
    # The stretched padding box (height="100%") keeps its valign
    assert doc.xpath('//table[@height]/tr/td[@valign="top"]')
    # A single cell with nothing to make it taller: no free space to align
    doc = parse(page('.b { padding: 4px; border: 1px solid red }', '<div class="b">a</div>'))
    assert doc.find('.//td').get('valign') is None


def test_flex_center():
    doc = parse(page('.f { display: flex; justify-content: center }',
                     '<div class="f"><span>a</span></div>'))
    cells = doc.findall('.//table/tr/td')
    assert len(cells) == 3
    assert cells[0].get('width') == cells[2].get('width') == '50%'


def test_flex_column():
    doc = parse(page('.f { display: flex; flex-direction: column; align-items: center; gap: 5px }',
                     '<div class="f"><p>a</p><p>b</p><p>c</p></div>'))
    table = doc.find('.//table')
    rows = table.findall('tr')
    assert len(rows) == 3
    assert all(r.find('td').get('align') == 'center' for r in rows)
    assert table.get('cellspacing') == '5'


def test_flex_wrap_splits_lines():
    tiles = ''.join(f'<div class="t">{i}</div>' for i in range(5))
    doc = parse(page('.f { display: flex; flex-wrap: wrap } .t { flex: 1 1 250px }',
                     f'<div class="f">{tiles}</div>'))
    lines = doc.find('.//table').findall('tr/td/table')
    assert [len(line.findall('tr/td')) for line in lines] == [3, 2]


# -- Grid -------------------------------------------------------------------------

def test_grid_fr_columns_to_percent():
    doc = parse(page('.g { display: grid; grid-template-columns: 1fr 2fr 1fr }',
                     '<div class="g"><div>a</div><div>b</div><div>c</div><div>d</div></div>'))
    rows = doc.find('.//table').findall('tr')
    assert len(rows) == 2
    assert [td.get('width') for td in rows[0]] == ['25%', '50%', '25%']
    assert len(rows[1]) == 3  # one cell with content, two empty


def test_grid_span_becomes_colspan_and_rowspan():
    doc = parse(page('.g { display: grid; grid-template-columns: repeat(3, 1fr) }'
                     ' .w { grid-column: span 2 } .t { grid-row: 1 / 3 }',
                     '<div class="g"><div class="t">T</div><div class="w">W</div>'
                     '<div>x</div><div>y</div></div>'))
    rows = doc.find('.//table').findall('tr')
    first = rows[0].findall('td')
    assert first[0].get('rowspan') == '2'
    assert first[1].get('colspan') == '2'
    assert first[1].get('width') == '67%'
    assert len(rows[1].findall('td')) == 2


def test_grid_template_areas():
    css = ('.g { display: grid; grid-template-columns: 200px 1fr;'
           ' grid-template-areas: "head head" "side main" }'
           ' .h { grid-area: head } .s { grid-area: side } .m { grid-area: main }')
    doc = parse(page(css, '<div class="g"><div class="m">M</div><div class="s">S</div><div class="h">H</div></div>'))
    rows = doc.find('.//table').findall('tr')
    assert rows[0].find('td').get('colspan') == '2'
    assert 'H' in rows[0].text_content()
    side, main = rows[1].findall('td')
    assert side.get('width') == '200' and 'S' in side.text_content()
    assert 'M' in main.text_content()



def test_inline_spacing_becomes_nbsp():
    doc = parse(page('a { margin: 0 8px }', '<p><a href="#">A</a><a href="#">B</a></p>'))
    first = doc.find('.//a')
    assert first.text_content().startswith('\u00a0') and first.text_content().endswith('\u00a0')


def test_webkit_box_is_block():
    doc = parse(page('.h { display: -webkit-box }', '<h3><span>Top</span><span class="h">Head</span></h3>'))
    assert doc.find('.//div').text_content().strip() == 'Head'


def test_wide_menu_row_wraps():
    links = ''.join(f'<li>Menu entry {i}</li>' for i in range(12))
    doc = parse(page('ul { display: flex; white-space: nowrap }', f'<ul>{links}</ul>'))
    assert len(doc.xpath('//table/tr/td/table')) > 1  # one table per line

@pytest.mark.parametrize('width, expected', [(800, 4), (400, 2)])
def test_grid_auto_fill(width, expected):
    cards = ''.join(f'<div>{i}</div>' for i in range(8))
    doc = parse(page('body { margin: 0 } .g { display: grid;'
                     ' grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)) }',
                     f'<div class="g">{cards}</div>'), viewport_width=width)
    assert len(doc.find('.//table').find('tr').findall('td')) == expected


def test_example_pages_convert():
    import pathlib
    from css2table.__main__ import file_loader
    examples = pathlib.Path(__file__).parent.parent / 'examples'
    for name in ('grid.html', 'flex.html'):
        out = convert((examples / name).read_bytes(), load_stylesheet=file_loader(str(examples)))
        assert '<table' in out and '<script' not in out


def test_rem_uses_root_font_size():
    doc, r = styles('html { font-size: 62.5% } p { font-size: 2rem }', '<p>t</p>')
    assert r.style(doc.find('.//p')).font_size == 20


def test_slider_wider_than_screen_wraps():
    slides = ''.join(f'<div style="width: 1024px">Slide {i}</div>' for i in range(3))
    doc = parse(page('.s { display: flex }', f'<div class="s">{slides}</div>'))
    assert all(td.get('width') in (None, '100%') for td in doc.iter('td'))
    assert len(doc.xpath('//table/tr/td/table')) == 3


def test_css_table_cells_become_one_row():
    doc = parse(page('ul { display: table } li { display: table-cell; white-space: nowrap }',
                     '<ul><li>A</li><li>B</li><li>C</li></ul>'))
    rows = [tr for tr in doc.iter('tr') if len(tr.findall('td')) == 3]
    assert rows and rows[0].find('td').get('nowrap') is not None


def test_text_transform_uppercase():
    doc = parse(page('.k { text-transform: uppercase }', '<p class="k">Meran <b>heute</b></p>'))
    assert 'MERAN HEUTE' in doc.find('.//body').text_content()


def test_empty_icon_boxes_are_removed():
    doc = parse(page('.i { padding: 10px; background: none }',
                     '<div class="i"><i></i></div><p>Text</p>'))
    assert len(doc.findall('.//table')) == 0
    assert 'Text' in doc.find('.//body').text_content()


def test_padding_top_for_fixed_header_is_ignored():
    doc = parse(page('main { padding-top: 160px; background: #eee }', '<main>Text</main>'))
    assert doc.find('.//table').get('cellpadding') == '0'


def test_image_width_from_css_not_file_size():
    doc = parse(page('img { width: 100%; height: auto }', '<img src="a.jpg" width="4000" height="2000">'))
    img = doc.find('.//img')
    assert img.get('width') == '100%' and img.get('height') is None


def test_link_without_decoration_from_inherit():
    doc = parse(page('a { text-decoration: inherit }', '<p><a href="#">x</a></p>'))
    assert 'text-decoration:none' in doc.find('.//a').get('style')


def test_grid_column_flow_puts_items_side_by_side():
    doc = parse(page('.g { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr) }',
                     '<div class="g"><div>a</div><div>b</div><div>c</div></div>'))
    assert len(doc.find('.//table/tr').findall('td')) == 3


def test_slider_of_fixed_width_cards_wraps():
    cards = ''.join(f'<li><div style="width: 13rem">Card {i}</div></li>' for i in range(8))
    doc = parse(page('ul { display: flex; gap: 16px }', f'<ul>{cards}</ul>'))
    assert len(doc.xpath('//table/tr/td/table')) > 1


def test_custom_property_redeclared_with_parent_value():
    # The later declaration wins even when it equals the inherited value
    doc, r = styles(':root { --c: red } p { --c: blue } p.x { --c: red } p { color: var(--c) }',
                    '<p class="x">t</p>')
    assert r.style(doc.find('.//p'))['color'] == 'red'


def test_stylesheets_are_compiled_once():
    from css2table.cascade import compile_css
    html = page('p { color: red }', '<p>t</p>')
    convert(html)
    hits = compile_css.cache_info().hits
    convert(html)
    assert compile_css.cache_info().hits > hits


def test_font_properties_not_duplicated_in_style():
    doc = parse(page('p { color: #c00; font-family: Georgia; font-weight: bold; text-align: center;'
                     ' font-size: 24px; font-style: italic }', '<p>x</p>'))
    p = doc.find('.//p')
    assert p.get('style') is None
    assert p.get('align') == 'center'
    font = p.find('font')
    assert (font.get('color'), font.get('face'), font.get('size')) == ('#cc0000', 'Georgia', '5')
    assert font.find('b/i') is not None


def test_style_keeps_what_html_cannot_express():
    doc = parse(page('div { font-size: 21px } span { font-weight: normal } a { color: #00c }'
                     ' a.n { text-decoration: none }',
                     '<div>t</div><p><b><span>n</span></b> <a href="#">u</a> <a class="n" href="#">n</a></p>'))
    # a size between the <font size> steps
    assert doc.find('.//div').get('style') == 'font-size:21px'
    assert doc.find('.//span').get('style') == 'font-weight:normal'
    # the underline of a link takes the color of the <a>, not of the <font> inside
    underlined, plain = doc.findall('.//a')
    assert underlined.get('style').startswith('color:#0000cc')
    assert plain.get('style') == 'text-decoration:none'
    assert plain.find('font').get('color') == '#0000cc'


# -- Pages written in HTML 4 (presentational attributes, quirks mode) ---------

QUIRKS = '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN">'


def test_quirks_mode_detection():
    assert quirks_mode(lxml.html.document_fromstring(QUIRKS + '<p>x'))
    assert quirks_mode(lxml.html.document_fromstring('<p>x'))
    assert not quirks_mode(lxml.html.document_fromstring('<!DOCTYPE html><p>x'))
    assert not quirks_mode(lxml.html.document_fromstring(
        '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN" '
        '"http://www.w3.org/TR/html4/loose.dtd"><p>x'))


def test_quirks_tables_do_not_inherit_alignment_and_size():
    body = '<center style="font-size: 20px"><table><tr><td>x</td></tr></table></center>'
    for doctype, align, size in ((QUIRKS, 'left', '16px'), ('<!DOCTYPE html>', 'center', '20px')):
        doc = lxml.html.document_fromstring(doctype + page('', body))
        style = StyleResolver(doc).style(doc.find('.//td'))
        assert (style['text-align'], style['font-size']) == (align, size)


def test_cells_inside_center_set_their_alignment():
    doc = parse(QUIRKS + '<body><center><table><tr><td>a</td></tr></table></center>')
    assert doc.find('.//td').get('align') == 'left'


def test_body_colors_and_link_colors_are_kept():
    doc = parse(QUIRKS + '<body bgcolor="#ffefd5" text="#333333" link="#000000" vlink="#000000">'
                '<p><a href="x">link</a></p>')
    body = doc.find('body')
    assert (body.get('bgcolor'), body.get('text'), body.get('link'), body.get('vlink')) == (
        '#ffefd5', '#333333', '#000000', '#000000')
    # The link has the color of <body link>: nothing to repeat
    a = doc.find('.//a')
    assert a.find('font') is None and 'color' not in (a.get('style') or '')


def test_font_tags_of_the_page_are_known_to_the_cascade():
    doc = parse(QUIRKS + '<body><font face="arial" size="-1"><h1>Title</h1>text</font>')
    # The page's own <font> is kept once, not wrapped in another one
    font = doc.find('.//body/font')
    assert (font.get('face'), font.get('size')) == ('Arial', '2')
    assert font.find('font') is None
    # h1 is 2em of the small font (26px), like in the browser
    assert doc.find('.//h1/font').get('size') == '5'


def test_nonbreaking_spaces_are_kept():
    doc = parse('<table><tr><td bgcolor="red">&nbsp;</td><td>a&nbsp;&nbsp;b</td></tr></table>')
    first, second = doc.iter('td')
    assert first.text == '\xa0'  # the cell keeps its background in legacy browsers
    assert second.text == 'a\xa0\xa0b'


# -- Smaller CSS features found on a forum (WoltLab) --------------------------

def test_before_and_after_text():
    doc = parse(page('dt::after { content: ":" } .t::before { content: " · " }'
                     ' .icon::before { content: "\\f101" }'
                     ' .glyph::before { content: "v"; font-family: siteicons }'
                     ' .deco::before { content: "x"; position: absolute }'
                     ' abbr::after { content: " (" attr(title) ")" }',
                     '<dl><dt>Posts</dt><dd>15</dd></dl><span class="t">today</span>'
                     '<i class="icon"></i><i class="glyph"></i><b class="deco">d</b>'
                     '<abbr title="HyperText">HTML</abbr>'))
    body = ' '.join(doc.find('body').itertext())
    assert 'Posts:' in body and ' · today' in body and 'HTML (HyperText)' in body
    assert '' not in body and 'v' not in body.split() and 'xd' not in body


def test_transparent_border_is_no_border():
    doc = parse(page('div { border: 1px solid rgba(0, 0, 0, 0); background: #eee; padding: 10px }',
                     '<div>box</div>'))
    assert doc.find('.//table').get('border') in (None, '0')


def test_image_max_height_keeps_aspect_ratio():
    doc = parse(page('img { max-height: 30px; width: auto }', '<img src="a.png" width="90" height="66">'))
    img = doc.find('.//img')
    assert (img.get('width'), img.get('height')) == ('41', '30')


def test_headings_without_margins_become_divs():
    doc = parse(page('h3 { margin: 0 } h4 { display: inline }', '<h3>A</h3><h2>B</h2><h4>C</h4>'))
    assert doc.find('.//h3') is None and doc.find('.//h4') is None
    assert doc.find('.//h2') is not None
    assert doc.xpath('//div//b[text()="A"]') and doc.xpath('//span/b[text()="C"]')


def test_margins_between_flex_items():
    doc = parse(page('.row { display: flex } .row span + span { margin-left: 12px }',
                     '<div class="row"><span>one</span><span>two</span></div>'))
    widths = [td.get('width') for td in doc.iter('td')]
    assert '12' in widths


def test_wrapping_list_of_names_is_running_text():
    doc = parse(page('ul { display: flex; flex-wrap: wrap; gap: 5px; list-style: none; padding: 0 }'
                     ' li:not(:last-child)::after { content: "," }',
                     '<ul>' + ''.join(f'<li><a href="#">User {i}</a></li>' for i in range(8)) + '</ul>'))
    cells = [td for td in doc.iter('td') if 'User' in ''.join(td.itertext())]
    assert len(cells) == 1  # one cell; the browser wraps the names
    assert 'User 0, User 1,' in ' '.join(''.join(cells[0].itertext()).split())


def test_grid_with_side_columns_stacks_the_middle_column():
    doc = parse(page('.node { display: grid; grid-template-areas: "icon title last" "icon stats last";'
                     ' grid-template-columns: min-content 1fr 40% }'
                     ' .i { grid-area: icon } .t { grid-area: title } .s { grid-area: stats }'
                     ' .l { grid-area: last }',
                     '<div class="node"><div class="i"><img src="i.png" width="20" height="20"></div>'
                     '<div class="t">Title</div><div class="s">Stats</div>'
                     '<div class="l">Last post<br>by someone<br>yesterday</div></div>'))
    outer = doc.find('.//table')
    rows = [tr for tr in outer.iter('tr') if tr.getparent() is outer or tr.getparent().getparent() is outer]
    assert len(rows) == 1
    assert not any(td.get('rowspan') for td in doc.iter('td'))


def test_inline_spacing_with_zero_font_size():
    # font-size: 0 on a container hides the whitespace between inline blocks
    html = page('.row { font-size: 0 } .row a { margin: 0 8px; font-size: 14px }',
                '<div class="row"><span style="padding: 0 4px">x</span><a href="#">A</a></div>')
    doc = parse(html)
    assert doc.xpath('//a')[0].text_content().strip('\xa0') == 'A'
