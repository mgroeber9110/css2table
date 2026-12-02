"""The public API: convert_file, file_loader and the command line."""

import subprocess
import sys

import css2table
from css2table import DEFAULT_VIEWPORT_WIDTH, convert, convert_file, file_loader
from css2table.__main__ import main


def test_public_names():
    assert set(css2table.__all__) >= {'convert', 'convert_file', 'file_loader',
                                      'DEFAULT_VIEWPORT_WIDTH', '__version__'}
    assert DEFAULT_VIEWPORT_WIDTH == 800
    assert css2table.__version__.count('.') >= 2


def test_file_loader(tmp_path):
    (tmp_path / 'a.css').write_text('p { color: red }', encoding='utf-8')
    load = file_loader(tmp_path)
    assert load('a.css') == 'p { color: red }'
    assert load(str(tmp_path / 'a.css')) == 'p { color: red }'
    assert load('missing.css') is None
    assert load('https://example.org/a.css') is None


def test_convert_file_loads_linked_stylesheets(tmp_path):
    (tmp_path / 'page_files').mkdir()
    (tmp_path / 'page_files' / 'style.css').write_text(
        '.row { display: flex } .row > div { flex: 1 }', encoding='utf-8')
    page = tmp_path / 'page.html'
    page.write_text('<html><head><link rel="stylesheet" href="page_files/style.css">'
                    '</head><body><div class="row"><div>a</div><div>b</div></div>'
                    '</body></html>', encoding='utf-8')
    html4 = convert_file(page)
    assert html4.startswith('<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01')
    assert 'width="50%">a</td>' in html4
    # Without the stylesheet the row is not a table
    assert '<td' not in convert_file(page, load_stylesheet=lambda href: None)


def test_cli(tmp_path, capsysbinary):
    page = tmp_path / 'in.html'
    page.write_text('<div style="display:flex"><p>a</p><p>b</p></div>', encoding='utf-8')
    out = tmp_path / 'out.html'
    main([str(page), '-o', str(out), '--encoding', 'iso-8859-1'])
    data = out.read_bytes()
    assert b'<table' in data and b'charset=iso-8859-1' in data
    main([str(page)])
    assert capsysbinary.readouterr().out == convert_file(page).encode('utf-8')


def test_cli_encoding_escapes_unknown_characters(tmp_path):
    page = tmp_path / 'in.html'
    page.write_text('<meta charset="utf-8"><p>Gr\u00fc\u00dfe \u20ac</p>', encoding='utf-8')
    out = tmp_path / 'out.html'
    main([str(page), '-o', str(out), '--encoding', 'iso-8859-1'])
    data = out.read_bytes()
    assert b'charset=utf-8' not in data
    assert 'Grüße'.encode('iso-8859-1') in data
    assert b'&#8364;' in data


def test_cli_version():
    result = subprocess.run([sys.executable, '-m', 'css2table', '--version'],
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == f'css2table {css2table.__version__}'
