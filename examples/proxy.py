"""Sample HTTP proxy that converts web pages with css2table, for interactive testing.

HTML pages are fetched, converted with css2table.convert() and sent to the
browser; images, stylesheets and all other files are passed through as they
are. The proxy uses only the Python standard library besides css2table.

Two ways to use it:

* As a proxy server: set the legacy browser's HTTP proxy to the machine and
  port of this script, then browse as usual.
* Without proxy settings: open http://localhost:8080/ and enter a URL, or go
  to http://localhost:8080/https://example.org/ directly. Links and images in
  the converted page point back through the proxy, so this also works in a
  modern browser for a quick comparison.

Legacy browsers cannot speak current TLS, so the proxy fetches http:// URLs
over https:// first and falls back to plain http if that fails. Links in
converted pages are rewritten from https:// to http:// so that the browser
keeps requesting them through the proxy.

    python examples/proxy.py [--host 0.0.0.0] [--port 8080] [--width 800]

This is a test tool, not a production server: it has no access control, does
not cache pages and forwards cookies without isolating sites. Only bind it to
an address that untrusted machines cannot reach.
"""

import argparse
import html
import http.client
import re
import sys
import threading
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urljoin, urlsplit, urlunsplit

from css2table import convert

TIMEOUT = 20
# Sites send their normal page only to browsers they know; a legacy user agent
# often gets a "browser not supported" page instead.
USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/131.0 Safari/537.36')
# Request headers taken over from the browser.
FORWARD_REQUEST = ('Accept', 'Accept-Language', 'Cookie', 'Content-Type',
                   'Referer')
# Response headers passed back to the browser.
FORWARD_RESPONSE = ('Content-Type', 'Last-Modified', 'Expires', 'Cache-Control',
                    'Set-Cookie')
# Errors of a failed download
FETCH_ERRORS = (urllib.error.URLError, http.client.HTTPException, OSError, ValueError)
# Characters that stay as they are when a URL is made ASCII-only
URL_SAFE = "%/:=&?~#+!$,;'@()*[]"
HOST = re.compile(r'^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$', re.IGNORECASE)
# Files that a server-relative request without a Referer may be asking for
FILE_EXTENSIONS = {'js', 'mjs', 'css', 'html', 'htm', 'json', 'ico', 'png', 'gif',
                   'jpg', 'jpeg', 'svg', 'webp', 'txt', 'xml', 'map', 'webmanifest'}
HTML_TYPES = ('text/html', 'application/xhtml+xml')
# Absolute URLs in the attributes of the converted page (lxml writes them
# with double quotes).
URL_ATTR = re.compile(r'''(\s(?:href|src|action|background)=")(https?://[^"]*)"''',
                      re.IGNORECASE)

START_PAGE = '''<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN">
<html><head><title>css2table proxy</title></head>
<body><h1>css2table proxy</h1>
<form action="/go" method="get">
URL: <input type="text" name="url" size="50" value="https://">
<input type="submit" value="Go">
</form>
<p>Or set this server as the HTTP proxy of your browser.</p>
</body></html>
'''


DEFAULT_PORTS = {'http': 80, 'https': 443}


def web_url(url):
    """url with lower-case scheme and host and without a default port.

    None if it is not an absolute http(s) URL.
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    try:
        port = parts.port
    except ValueError:  # not a number or out of range
        return None
    if scheme not in DEFAULT_PORTS or not parts.hostname:
        return None
    host = parts.hostname
    if ':' in host:  # IPv6
        host = '[%s]' % host
    if port is not None and port != DEFAULT_PORTS[scheme]:
        host += ':%d' % port
    userinfo = parts.netloc.rpartition('@')[0]
    netloc = userinfo + '@' + host if userinfo else host
    return urlunsplit((scheme, netloc, parts.path or '/', parts.query, parts.fragment))


class Fetcher:
    """Fetches URLs, trying https:// first for http:// URLs."""

    def __init__(self, upgrade=True):
        self.upgrade = upgrade
        self.plain_hosts = set()  # hosts where https failed
        self.stylesheets = {}
        self.lock = threading.Lock()
        # Follows redirects; uses the proxy from the environment, if any.
        self.opener = urllib.request.build_opener()

    def open(self, url, headers=None, data=None, method='GET'):
        """Return (response, final url). HTTP errors are returned as responses."""
        urls = [url]
        parts = urlsplit(url)
        # Only on the default port: a server on another port rarely speaks TLS there.
        if (self.upgrade and parts.scheme == 'http' and parts.port is None
                and parts.netloc not in self.plain_hosts):
            urls.insert(0, 'https' + url[4:])
        headers = dict(headers or {})
        headers['User-Agent'] = USER_AGENT
        for i, candidate in enumerate(urls):
            request = urllib.request.Request(candidate, data=data, headers=headers,
                                             method=method)
            try:
                response = self.opener.open(request, timeout=TIMEOUT)
                return response, response.geturl()
            except urllib.error.HTTPError as e:
                return e, e.geturl()
            except FETCH_ERRORS:
                if i == len(urls) - 1:
                    raise
                with self.lock:
                    self.plain_hosts.add(parts.netloc)

    def stylesheet(self, url):
        """Loader for css2table: CSS text of a linked stylesheet, or None."""
        if urlsplit(url).scheme not in ('http', 'https'):
            return None
        with self.lock:
            if url in self.stylesheets:
                return self.stylesheets[url]
        try:
            response, _ = self.open(quote(url, safe=URL_SAFE),
                                    {'Accept': 'text/css,*/*;q=0.1'})
            with response:
                body = response.read() if response.status == 200 else None
                charset = response.headers.get_content_charset() or 'utf-8'
        except FETCH_ERRORS:
            body = None
        css = body.decode(charset, errors='replace') if body is not None else None
        with self.lock:
            if len(self.stylesheets) >= 256:
                self.stylesheets.clear()
            self.stylesheets[url] = css
        return css


class Handler(BaseHTTPRequestHandler):
    server_version = 'css2table-proxy'
    # Set by main()
    fetcher = None
    width = 800
    encoding = 'utf-8'

    def do_GET(self):
        self.handle_request()

    def do_HEAD(self):
        self.handle_request()

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        self.handle_request(self.rfile.read(length))

    def do_CONNECT(self):
        self.send_error(501, 'HTTPS through this proxy is not supported')

    def handle_request(self, data=None):
        try:  # http.server reads the request line as Latin-1
            self.path = self.path.encode('latin-1').decode('utf-8')
        except UnicodeError:
            pass
        url = web_url(self.path)
        if url:
            # The browser uses us as its proxy: the path is the full URL.
            prefix = ''
        else:
            # Direct request: http://localhost:8080/<url>
            prefix = 'http://%s/' % self.headers.get(
                'Host', '%s:%d' % self.server.server_address[:2])
            if self.headers.get('Service-Worker') == 'script':
                # A service worker that some other app registered for this
                # address. A 404 makes the browser unregister it.
                return self.send_error(404, 'No service workers here')
            url = self.target_url(prefix)
            if url is None:
                return self.send_body(200, 'text/html; charset=utf-8',
                                      START_PAGE.encode())
            if not url:
                return self.send_error(404, 'Not a URL: %s' % self.path)
        url = quote(url, safe=URL_SAFE)  # browsers may send raw non-ASCII
        headers = {k: self.headers[k] for k in FORWARD_REQUEST if self.headers[k]}
        if prefix and headers.get('Referer', '').startswith(prefix):
            headers['Referer'] = headers['Referer'][len(prefix):]
        try:
            response, final_url = self.fetcher.open(url, headers, data, self.command)
            with response:
                body = response.read()
        except FETCH_ERRORS as e:
            return self.send_error(502, 'Cannot fetch %s: %r' % (url, e))
        content_type = response.headers.get_content_type()
        extra = [(k, v) for k in FORWARD_RESPONSE[1:]
                 for v in response.headers.get_all(k) or ()]
        if content_type in HTML_TYPES and body.strip():
            charset = response.headers.get_content_charset()
            try:
                body = self.convert(body, charset, final_url, prefix)
            except Exception:
                self.log_error('Cannot convert %s:\n%s', url, traceback.format_exc())
                return self.send_error(500, 'Cannot convert %s' % url)
            type_header = 'text/html; charset=' + self.encoding
            extra = [(k, v) for k, v in extra if k != 'Last-Modified']
        else:
            type_header = response.headers.get('Content-Type')
        self.send_body(response.status, type_header, body, extra)

    def target_url(self, prefix):
        """URL requested in direct mode: '' if there is none, None for the start page."""
        path = self.path[1:]
        if path.startswith('go?'):
            path = parse_qs(path[3:]).get('url', [''])[0].strip()
        if not path:
            return None
        url = web_url(path)
        if url:
            return url
        # A link that is relative to the server root (/script.js, /favicon.ico):
        # resolve it against the page it came from.
        referer = self.headers.get('Referer', '')
        page = web_url(referer[len(prefix):]) if referer.startswith(prefix) else None
        if page:
            return urljoin(page, '/' + path)
        # A URL typed without scheme (example.org/page, example.org:8080/page)
        host = path.split('/', 1)[0].split(':')[0]
        if HOST.match(host) and host.rsplit('.', 1)[1].lower() not in FILE_EXTENSIONS:
            return web_url('http://' + path) or ''
        return ''

    def convert(self, body, charset, url, prefix):
        source = body
        if charset:
            try:
                source = body.decode(charset, errors='replace')
            except LookupError:
                pass
        try:
            result = convert(source, viewport_width=self.width, base_url=url,
                             load_stylesheet=self.fetcher.stylesheet)
        except ValueError:  # str with an XML encoding declaration
            result = convert(body, viewport_width=self.width, base_url=url,
                             load_stylesheet=self.fetcher.stylesheet)
        result = URL_ATTR.sub(lambda m: m.group(1) + self.link(m.group(2), prefix) + '"',
                              result)
        result = result.replace('charset=utf-8', 'charset=' + self.encoding, 1)
        return result.encode(self.encoding, errors='xmlcharrefreplace')

    def link(self, url, prefix):
        """URL that leads the browser back through the proxy."""
        url = html.unescape(url)
        url = web_url(url) or url
        if prefix:
            url = prefix + url
        elif self.fetcher.upgrade and url.startswith('https://') and urlsplit(url).port is None:
            url = 'http://' + url[8:]
        return html.escape(url)

    def send_body(self, status, content_type, body, headers=()):
        self.send_response(status)
        if content_type:
            self.send_header('Content-Type', content_type)
        for key, value in headers:
            self.send_header(key, value)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)


def make_server(host='127.0.0.1', port=8080, width=800, encoding='utf-8', upgrade=True):
    handler = type('ConfiguredHandler', (Handler,), {
        'fetcher': Fetcher(upgrade), 'width': width, 'encoding': encoding})
    return ThreadingHTTPServer((host, port), handler)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--host', default='127.0.0.1',
                        help='address to listen on (default: 127.0.0.1; '
                             '0.0.0.0 for other machines)')
    parser.add_argument('--port', type=int, default=8080, help='port (default: 8080)')
    parser.add_argument('-w', '--width', type=int, default=800,
                        help='assumed screen width in px (default: 800)')
    parser.add_argument('--encoding', default='utf-8',
                        help='character set of converted pages, e.g. iso-8859-1 '
                             '(default: utf-8)')
    parser.add_argument('--no-https-upgrade', dest='upgrade', action='store_false',
                        help='fetch http:// URLs as they are and keep https:// links')
    args = parser.parse_args(argv)
    server = make_server(args.host, args.port, args.width, args.encoding, args.upgrade)
    print('css2table proxy on http://%s:%d/' % server.server_address[:2], file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
