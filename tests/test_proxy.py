"""Tests for the sample proxy in examples/proxy.py against a local web server."""

import http.client
import importlib.util
import pathlib
import socket
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlsplit

import pytest

spec = importlib.util.spec_from_file_location(
    'proxy', pathlib.Path(__file__).parent.parent / 'examples' / 'proxy.py')
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)

PNG = b'\x89PNG\r\n\x1a\n' + bytes(range(256))
FILES = {
    '/': ('text/html; charset=utf-8',
          '<html><head><link rel="stylesheet" href="/style.css"></head><body>'
          '<div class="row"><div>Grüße</div><div><img src="/logo.png"></div></div>'
          '<a href="https://example.org/x?a=1&amp;b=2">out</a></body></html>'.encode()),
    '/style.css': ('text/css', b'.row { display: flex }'),
    '/logo.png': ('image/png', PNG),
}


class Upstream(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in FILES:
            self.send_error(404)
            return
        content_type, body = FILES[self.path]
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class QuietProxy(proxy.Handler):
    def log_message(self, *args):
        pass


def serve(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return 'http://%s:%d' % server.server_address[:2]


@pytest.fixture(scope='module')
def servers():
    upstream = ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
    handler = type('Handler', (QuietProxy,), {
        'fetcher': proxy.Fetcher(upgrade=True), 'encoding': 'iso-8859-1'})
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    yield serve(upstream), serve(server)
    for s in (upstream, server):
        s.shutdown()
        s.server_close()


def via_proxy(proxy_url, url):
    """Request url the way a browser does that uses proxy_url as its HTTP proxy.

    (urllib's ProxyHandler would skip the proxy for 127.0.0.1 if no_proxy is set.)
    """
    connection = http.client.HTTPConnection(urlsplit(proxy_url).netloc, timeout=30)
    try:
        connection.request('GET', url)
        response = connection.getresponse()
        body = response.read()
        if response.status >= 400:
            raise urllib.error.HTTPError(url, response.status, response.reason,
                                         response.headers, None)
        return response.headers, body
    finally:
        connection.close()


def direct(url):
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            url, timeout=30) as response:
        return response.headers, response.read()


def test_converts_html_as_http_proxy(servers):
    upstream, server = servers
    headers, body = via_proxy(server, upstream + '/')
    assert headers['Content-Type'] == 'text/html; charset=iso-8859-1'
    page = body.decode('iso-8859-1')
    assert page.startswith('<!DOCTYPE HTML PUBLIC')
    assert '<table' in page                        # the flex row became a table
    assert 'Grüße' in page
    assert 'src="%s/logo.png"' % upstream in page  # absolute, through the proxy again
    # https links are downgraded so the legacy browser keeps using the proxy
    assert 'href="http://example.org/x?a=1&amp;b=2"' in page


def test_passes_other_files_through(servers):
    upstream, server = servers
    headers, body = via_proxy(server, upstream + '/logo.png')
    assert headers['Content-Type'] == 'image/png'
    assert body == PNG
    headers, body = via_proxy(server, upstream + '/style.css')
    assert body == FILES['/style.css'][1]


def test_direct_url_in_path(servers):
    upstream, server = servers
    _, body = direct(server + '/' + upstream + '/')
    page = body.decode('iso-8859-1')
    assert '<table' in page
    assert 'src="%s/%s/logo.png"' % (server, upstream) in page
    assert 'href="%s/https://example.org/x?a=1&amp;b=2"' % server in page
    _, image = direct(server + '/' + upstream + '/logo.png')
    assert image == PNG


def test_start_page_and_form(servers):
    upstream, server = servers
    _, body = direct(server + '/')
    assert b'<form action="/go"' in body
    _, body = direct(server + '/go?url=' + quote(upstream + '/', safe=''))
    assert b'<table' in body


def test_upstream_errors_are_passed_on(servers):
    upstream, server = servers
    with pytest.raises(urllib.error.HTTPError) as error:
        via_proxy(server, upstream + '/missing')
    assert error.value.code == 404


def direct_request(url, headers):
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            request, timeout=30) as response:
        return response.read()


def test_root_relative_requests_use_the_referer(servers):
    upstream, server = servers
    # e.g. a script or favicon that the browser requests from the proxy's root
    page = server + '/' + upstream + '/article'
    assert direct_request(server + '/logo.png', {'Referer': page}) == PNG


def test_unknown_root_relative_requests_are_not_fetched(servers):
    _, server = servers
    for path, headers in (('/workbox-b3c04f83.js', {}),
                          ('/sw.js', {'Service-Worker': 'script'})):
        with pytest.raises(urllib.error.HTTPError) as error:
            direct_request(server + path, headers)
        assert error.value.code == 404


def test_non_ascii_urls_are_quoted(servers):
    upstream, server = servers
    status, _ = raw_get(server, upstream + '/café')
    assert status == 404  # passed on from the upstream server, not a proxy error


def raw_get(proxy_url, url):
    """Send the URL as raw UTF-8, as some browsers do (http.client refuses that)."""
    with socket.create_connection(
            (urlsplit(proxy_url).hostname, urlsplit(proxy_url).port), timeout=30) as sock:
        sock.sendall(b'GET ' + url.encode() + b' HTTP/1.0\r\n\r\n')
        response = b''
        while chunk := sock.recv(65536):
            response += chunk
    return int(response.split()[1]), response


def test_upper_case_scheme_and_port(servers):
    upstream, server = servers
    url = upstream.replace('http://', 'HTTP://') + '/'
    _, body = via_proxy(server, url)
    assert b'<table' in body
    _, image = direct(server + '/' + url + 'logo.png')
    assert image == PNG


@pytest.mark.parametrize('url, expected', [
    ('HTTP://www.example.org:80/', 'http://www.example.org/'),
    ('https://WWW.Example.org:443/a?b=1', 'https://www.example.org/a?b=1'),
    ('http://example.org:8080', 'http://example.org:8080/'),
    ('http://[::1]:80/x', 'http://[::1]/x'),
    ('ftp://example.org/', None),
    ('http://example.org:port/', None),
    ('workbox-b3c04f83.js', None),
])
def test_web_url(url, expected):
    assert proxy.web_url(url) == expected
