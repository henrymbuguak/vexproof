from __future__ import annotations

from pathlib import Path

from tests.codebase import LIBRARY, build
from vexproof.evidence.paths import find_path, registry_edges
from vexproof.static.django_requests import RULE, request_classes, request_routes

REQUESTS = {
    "django/__init__.py": "",
    "django/core/__init__.py": "",
    "django/core/wsgi.py": """\
from django.core.handlers.wsgi import WSGIHandler


def get_wsgi_application():
    return WSGIHandler()
""",
    "django/core/handlers/__init__.py": "",
    "django/core/handlers/wsgi.py": """\
from django.http.request import HttpRequest


class WSGIRequest(HttpRequest):
    def _get_post(self):
        self._load_post_and_files()
        return self._post

    def _set_post(self, post):
        self._post = post

    @property
    def FILES(self):
        self._load_post_and_files()
        return self._files

    POST = property(_get_post, _set_post)


class WSGIHandler:
    request_class = WSGIRequest

    def __call__(self, environ, start_response):
        return self.request_class(environ)
""",
    "django/http/__init__.py": "",
    "django/http/multipartparser.py": """\
class MultiPartParser:
    def __init__(self, data):
        self.data = data

    def parse(self):
        return self.data
""",
    "django/http/request.py": """\
from django.http.multipartparser import MultiPartParser


class HttpRequest:
    def get_host(self):
        return "localhost"

    def parse_file_upload(self, data):
        parser = MultiPartParser(data)
        return parser.parse()

    def _load_post_and_files(self):
        self._post = self.parse_file_upload(self.body)
""",
    "django/urls/__init__.py": "from django.urls.conf import path\n",
    "django/urls/conf.py": "def path(route, view, name=None):\n    return (route, view)\n",
    "django/views/__init__.py": "",
    "django/views/generic/__init__.py": "",
    "django/views/generic/base.py": "class View:\n    def dispatch(self, request):\n"
    "        return None\n",
    "rest_framework/__init__.py": "",
    "rest_framework/views.py": "from django.views.generic.base import View\n\n\n"
    "class APIView(View):\n    pass\n",
}
WSGI = "from django.core.wsgi import get_wsgi_application\n\napplication = get_wsgi_application()\n"
VIEWS = """\
from django.views.generic.base import View
from rest_framework.views import APIView


def upload(request):
    data = request.POST
    return request.get_host(), data


def helper(request):
    return request.POST


class Upload(View):
    def post(self, request):
        return request.FILES


class Api(APIView):
    def post(self, request):
        return request.POST
"""
URLS = """\
from django.urls import path
from shop import views

urlpatterns = [path("upload/", views.upload)]
"""
PROJECT = {"shop/__init__.py": "", "shop/views.py": VIEWS, "shop/urls.py": URLS}
WSGI_REQUEST = "django.core.handlers.wsgi.WSGIRequest"
PARSE = "django.http.multipartparser.MultiPartParser.parse"


def _index(tmp_path: Path, project: dict[str, str]):  # type: ignore[no-untyped-def]
    return build(tmp_path, library={**LIBRARY, **REQUESTS}, project=project)[1]


def test_a_routed_view_reaches_what_its_request_runs(tmp_path: Path) -> None:
    index = _index(tmp_path, {**PROJECT, "shop/wsgi.py": WSGI})
    assert request_classes(index) == {WSGI_REQUEST: "django.core.handlers.wsgi.WSGIHandler"}
    routes = {(r.caller, r.line, r.callee) for r in request_routes(index)}
    assert routes == {
        ("shop.views.upload", 6, f"{WSGI_REQUEST}._get_post"),  # POST = property(_get_post, ...)
        ("shop.views.upload", 7, "django.http.request.HttpRequest.get_host"),  # a method call
        ("shop.views.Upload.post", 16, f"{WSGI_REQUEST}.FILES"),  # @property
    }  # helper is routed by no URL config; Api gets REST framework's Request
    assert {r.rule for r in request_routes(index)} == {RULE}
    assert {r.view for r in request_routes(index)} == {WSGI_REQUEST}

    found = find_path(index.scope(PARSE), index, registry_edges(index))
    assert found.path is not None, found.rejected
    hops = [(h.symbol, h.via, h.certain) for h in found.path.hops]
    assert all(certain for _, _, certain in hops), hops
    assert hops[1][1] == RULE
    assert hops[-1][0] == PARSE


def test_no_request_route_without_a_server_entry(tmp_path: Path) -> None:
    index = _index(tmp_path, PROJECT)
    assert request_classes(index) == {}
    assert request_routes(index) == []
