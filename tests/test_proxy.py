"""Tests for the sample proxy in examples/proxy.py against a local web server."""

import http.client
import importlib.util
import pathlib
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
