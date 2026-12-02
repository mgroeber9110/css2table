"""Command line: python -m css2table input.html [-o output.html]"""

import argparse
import os
import sys

from . import __version__
from .api import file_loader
from .convert import DEFAULT_VIEWPORT_WIDTH, convert

__all__ = ['main', 'file_loader']  # file_loader is re-exported for old imports


def main(argv=None):
    """Run the ``css2table`` command line tool with ``argv`` (default: sys.argv)."""
    parser = argparse.ArgumentParser(
        prog='css2table',
        description='Convert the CSS layout of an HTML page into HTML 4.01 tables.')
    parser.add_argument('input', help='HTML file (- for stdin)')
    parser.add_argument('-o', '--output', help='output file (default: stdout)')
    parser.add_argument('-w', '--width', type=int, default=DEFAULT_VIEWPORT_WIDTH,
                        help=f'assumed screen width in px (default: {DEFAULT_VIEWPORT_WIDTH})')
    parser.add_argument('--base-url', help='base URL for relative links and images')
    parser.add_argument('--encoding', default='utf-8',
                        help='output character set, e.g. iso-8859-1 (default: utf-8)')
    parser.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    args = parser.parse_args(argv)

    if args.input == '-':
        html, base_dir = sys.stdin.buffer.read(), os.getcwd()
    else:
        with open(args.input, 'rb') as f:
            html = f.read()
        base_dir = os.path.dirname(os.path.abspath(args.input))

    result = convert(html, viewport_width=args.width, base_url=args.base_url,
                     load_stylesheet=file_loader(base_dir))
    # Old browsers often handle iso-8859-1 better than UTF-8; characters the
    # charset cannot represent become numeric character references
    result = result.replace('charset=utf-8', 'charset=' + args.encoding, 1)
    data = result.encode(args.encoding, errors='xmlcharrefreplace')
    if args.output:
        with open(args.output, 'wb') as f:
            f.write(data)
    else:
        sys.stdout.buffer.write(data)


if __name__ == '__main__':
    main()
