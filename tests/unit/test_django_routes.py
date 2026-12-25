from __future__ import annotations

from pathlib import Path

from tests.codebase import LIBRARY, PROJECT, build
from vexproof.evidence.paths import Step, VerifiedPath, registry_edges, verify_path
from vexproof.static.codeindex import CodeIndex
from vexproof.static.django_routes import admin_login_routes, admin_upload_routes

DJANGO = {
    "django/__init__.py": "",
    "django/db/__init__.py": "",
    "django/db/models/__init__.py": "from django.db.models.fields.files import ImageField\n"
    "class Model:\n    pass\n",
    "django/db/models/fields/__init__.py": "",
    "django/db/models/fields/files.py": "class ImageField:\n    pass\n",
    "django/forms/__init__.py": "",
    "django/forms/fields.py": """\
from PIL import Image


class ImageField:
    def to_python(self, data):
        return Image.open(data)
""",
    "django/contrib/__init__.py": "",
    "django/contrib/admin/__init__.py": "from django.contrib.admin.sites import site\n"
    "from django.contrib.admin import options\n",
    "django/contrib/admin/options.py": "class ModelAdmin:\n    pass\n",
    "django/contrib/admin/sites.py": """\
import django.forms.fields
from django.contrib.admin.forms import AdminAuthenticationForm


class AdminSite:
    def register(self, model, admin_class=None):
        return model

    @property
    def urls(self):
        return []


site = AdminSite()
""",
    "django/contrib/admin/forms.py": """\
from django.contrib.auth.forms import AuthenticationForm


class AdminAuthenticationForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        return user
""",
    "django/contrib/auth/__init__.py": "",
    "django/contrib/auth/forms.py": """\
class AuthenticationForm:
    def clean(self):
        return self.confirm_login_allowed(None)

    def confirm_login_allowed(self, user):
        return user
""",
}
SHOP = {
    "shop/models.py": "from django.db import models\n\n\nclass Product(models.Model):\n"
    "    image = models.ImageField()\n",
    "shop/admin.py": "from django.contrib import admin\nfrom .models import Product\n\n"
    "admin.site.register(Product)\n",
    "shop/urls.py": "from django.contrib import admin\n\nurlpatterns = [admin.site.urls]\n",
}


def test_admin_upload_route(tmp_path: Path) -> None:
    _, index, _ = build(tmp_path, library={**LIBRARY, **DJANGO}, project={**PROJECT, **SHOP})
    routes = admin_upload_routes(index)
    assert [(r.caller, r.line, r.callee, r.rule) for r in routes] == [
        ("shop.admin", 4, "django.forms.fields.ImageField.to_python", "django_admin_upload")
    ]
    assert routes[0].note == (
        "the admin form for shop.models.Product validates uploads to its 'image' field "
        "(shop/models.py:5) with django.forms.fields.ImageField"
    )
    registry_edges(index)  # registers the route with the verifier
    path = verify_path(
        [
            Step("shop.admin", 4),
            Step("django.forms.fields.ImageField.to_python", 6),
            Step("PIL.Image.open", 23),
            Step("PIL.ImageFile.ImageFile.__init__", 7),
            Step("PIL.IcoPlugin.IcoImageFile._open", 18),
            Step("PIL.IcoPlugin.IcoImageFile.load", 21),
            Step("PIL.IcoPlugin.IcoFile.getimage", 12),
            Step("PIL.IcoPlugin.IcoFile.frame", 8),
        ],
        "PIL.IcoPlugin.IcoFile.frame",
        index,
    )
    assert isinstance(path, VerifiedPath), path
    assert path.possible_hops == 0
    assert path.hops[1].via == "django_admin_upload"


def test_no_route_without_all_three(tmp_path: Path) -> None:
    unmounted = {**SHOP, "shop/urls.py": "urlpatterns = []\n"}
    _, index, _ = build(
        tmp_path / "a", library={**LIBRARY, **DJANGO}, project={**PROJECT, **unmounted}
    )
    assert admin_upload_routes(index) == []
    unregistered = {**SHOP, "shop/admin.py": "from django.contrib import admin\n"}
    _, index, _ = build(
        tmp_path / "b", library={**LIBRARY, **DJANGO}, project={**PROJECT, **unregistered}
    )
    assert admin_upload_routes(index) == []


def test_admin_login_route(tmp_path: Path) -> None:
    _, index, _ = build(tmp_path, library={**LIBRARY, **DJANGO}, project={**PROJECT, **SHOP})
    routes = admin_login_routes(index)
    assert [(r.caller, r.line, r.callee, r.rule) for r in routes] == [
        ("shop.urls", 3, "django.contrib.auth.forms.AuthenticationForm.clean", "django_admin_login")
    ]
    assert "AdminAuthenticationForm (clean() from django.contrib.auth.forms" in routes[0].note
    registry_edges(index)
    path = verify_path(
        [Step("shop.urls", 3), Step("django.contrib.auth.forms.AuthenticationForm.clean", 2)],
        "django.contrib.auth.forms.AuthenticationForm.clean",
        index,
    )
    assert isinstance(path, VerifiedPath), path
    assert path.hops[1].via == "django_admin_login"


def test_no_login_route_with_a_custom_login_form_or_no_mount(tmp_path: Path) -> None:
    custom = {**SHOP, "shop/admin.py": SHOP["shop/admin.py"] + "admin.site.login_form = None\n"}
    _, index, _ = build(
        tmp_path / "a", library={**LIBRARY, **DJANGO}, project={**PROJECT, **custom}
    )
    assert admin_login_routes(index) == []
    unmounted = {**SHOP, "shop/urls.py": "urlpatterns = []\n"}
    _, index, _ = build(
        tmp_path / "b", library={**LIBRARY, **DJANGO}, project={**PROJECT, **unmounted}
    )
    assert admin_login_routes(index) == []


VIEWS = {
    "django/urls/__init__.py": "from django.urls.conf import include, path\n",
    "django/urls/conf.py": """\
def include(arg, namespace=None):
    return arg


def path(route, view, name=None):
    return (route, view)
""",
    "django/views/__init__.py": "",
    "django/views/generic/__init__.py": "",
    "django/views/generic/base.py": """\
class View:
    @classmethod
    def as_view(cls, **initkwargs):
        def view(request):
            return cls().dispatch(request)

        return view

    def dispatch(self, request):
        return getattr(self, request.method.lower())(request)

    def options(self, request):
        return None
""",
    "django/views/generic/edit.py": """\
from django.views.generic.base import View


class ProcessFormView(View):
    def get(self, request):
        return None

    def post(self, request):
        form = self.get_form()
        return self.form_valid(form)


class FormView(ProcessFormView):
    form_class = None

    def get_form(self):
        return self.form_class()

    def form_valid(self, form):
        return None
""",
    "django/contrib/auth/views.py": """\
from django.contrib.auth.forms import PasswordResetForm
from django.views.generic.edit import FormView


class PasswordResetView(FormView):
    form_class = PasswordResetForm

    def form_valid(self, form):
        form.save()
        return None
""",
    "django/contrib/auth/urls.py": """\
from django.contrib.auth import views
from django.urls import path

urlpatterns = [path("password_reset/", views.PasswordResetView.as_view())]
""",
}
RESET_FORMS = (
    DJANGO["django/contrib/auth/forms.py"]
    + """

class PasswordResetForm:
    def save(self):
        self.send_mail()

    def send_mail(self):
        return None
"""
)
SEND_MAIL = "django.contrib.auth.forms.PasswordResetForm.send_mail"
POST = "django.views.generic.edit.ProcessFormView.post"


def _views_index(tmp_path: Path, urls: str, more: dict[str, str] | None = None) -> CodeIndex:
    forms = {"django/contrib/auth/forms.py": RESET_FORMS}
    library = {**LIBRARY, **DJANGO, **VIEWS, **forms, **(more or {})}
    project = {**PROJECT, **SHOP, "shop/urls.py": urls}
    return build(tmp_path, library=library, project=project)[1]


def test_an_included_library_url_config_routes_its_views(tmp_path: Path) -> None:
    from vexproof.evidence.paths import find_path
    from vexproof.static.django_routes import view_routes

    index = _views_index(
        tmp_path,
        "from django.urls import include, path\n\n"
        'urlpatterns = [path("accounts/", include("django.contrib.auth.urls"))]\n',
    )
    routes = view_routes(index)
    assert [(r.caller, r.line, r.callee) for r in routes] == [
        ("shop.urls", 3, "django.views.generic.edit.ProcessFormView.get"),
        ("shop.urls", 3, POST),
    ]
    assert "routed by django.contrib.auth.urls (shop/urls.py:3)" in routes[1].note
    edges = registry_edges(index)
    found = find_path(index.scope(SEND_MAIL), index, edges)  # type: ignore[arg-type]
    assert found.path is not None, found.rejected
    assert [h.symbol for h in found.path.hops] == [
        "shop.urls", POST, "django.contrib.auth.views.PasswordResetView.form_valid",
        "django.contrib.auth.forms.PasswordResetForm.save", SEND_MAIL,
    ]  # fmt: skip
    assert found.path.hops[1].via == "django_url_route"
    assert found.path.possible_hops == 1  # form.save(): the model judges what form is


def test_a_library_view_mounted_with_as_view_is_routed(tmp_path: Path) -> None:
    from vexproof.static.django_routes import view_routes

    index = _views_index(
        tmp_path,
        "from django.contrib.auth import views as auth_views\nfrom django.urls import path\n\n"
        'urlpatterns = [path("reset/", auth_views.PasswordResetView.as_view())]\n',
    )
    assert [(r.line, r.callee) for r in view_routes(index)] == [
        (4, "django.views.generic.edit.ProcessFormView.get"), (4, POST)
    ]  # fmt: skip


def test_views_that_share_a_handler_keep_one_order(tmp_path: Path) -> None:
    """The last of them names the route in the alert's note, so ties must not depend on chance."""
    from vexproof.static.django_routes import view_routes

    names = ["Epsilon", "Beta", "Zeta", "Alpha", "Delta", "Gamma"]
    views = "from django.views.generic.edit import FormView\n" + "".join(
        f"\n\nclass {n}(FormView):\n    pass\n" for n in names
    )
    index = _views_index(
        tmp_path,
        "from django.urls import path\nfrom django.contrib.auth import extra\n\n"
        "urlpatterns = [" + ", ".join(f'path("{n}/", extra.{n}.as_view())' for n in names) + "]\n",
        {"django/contrib/auth/extra.py": views},
    )
    shared = [r.view for r in view_routes(index) if r.callee == POST]
    assert shared == [f"django.contrib.auth.extra.{n}" for n in sorted(names)]


def test_project_handlers_and_unmounted_views_get_no_route(tmp_path: Path) -> None:
    from vexproof.static.django_routes import view_routes

    own = (
        "from django.urls import path\nfrom django.views.generic.edit import FormView\n\n\n"
        "class Contact(FormView):\n    def post(self, request):\n        return None\n\n\n"
        'urlpatterns = [path("contact/", Contact.as_view())]\n'
    )
    index = _views_index(tmp_path / "a", own)
    assert [r.callee for r in view_routes(index)] == [
        "django.views.generic.edit.ProcessFormView.get"  # post is the project's own
    ]
    assert view_routes(_views_index(tmp_path / "b", "urlpatterns = []\n")) == []


TRANSLATION = {
    "django/utils/__init__.py": "",
    "django/utils/translation/__init__.py": """\
class Trans:
    def __getattr__(self, name):
        from django.utils.translation import trans_real

        setattr(self, name, getattr(trans_real, name))
        return getattr(trans_real, name)


_trans = Trans()


def get_language_from_request(request):
    return _trans.get_language_from_request(request)
""",
    "django/utils/translation/trans_real.py": """\
def get_language_from_request(request):
    return parse_accept_lang_header(request)


def parse_accept_lang_header(value):
    return value
""",
    "django/middleware/__init__.py": "",
    "django/middleware/locale.py": """\
from django.utils import translation


class LocaleMiddleware:
    def process_request(self, request):
        return translation.get_language_from_request(request)
""",
}
PARSE = "django.utils.translation.trans_real.parse_accept_lang_header"


def test_translation_calls_reach_trans_real(tmp_path: Path) -> None:
    from vexproof.evidence.paths import find_path

    view = (
        "from django.middleware.locale import LocaleMiddleware\n\n\n"
        "def page(request):\n    return LocaleMiddleware().process_request(request)\n"
    )
    library = {**LIBRARY, **DJANGO, **TRANSLATION}
    index = build(tmp_path / "a", library=library, project={**PROJECT, "shop/lang.py": view})[1]
    found = find_path(index.scope(PARSE), index, registry_edges(index))  # type: ignore[arg-type]
    assert found.path is not None, found.rejected
    hops = [(h.symbol, h.via, h.certain) for h in found.path.hops]
    assert ("django.utils.translation.trans_real.get_language_from_request",
            "django_trans_delegation", True) in hops  # fmt: skip
    off = {**PROJECT, "shop/lang.py": view, "shop/settings.py": "USE_I18N = False\n"}
    index = build(tmp_path / "b", library=library, project=off)[1]
    assert find_path(index.scope(PARSE), index, registry_edges(index)).path is None  # type: ignore[arg-type]


def test_a_routed_view_keeps_its_class_on_later_self_calls(tmp_path: Path) -> None:
    """The djangogirls false alarm: TemplateView.get, routed for one view, must not continue to
    another view's get_context_data through `self.get_context_data()`."""
    from vexproof.evidence.paths import find_path

    views = {
        **VIEWS,
        "django/views/generic/base.py": VIEWS["django/views/generic/base.py"]
        + """

class TemplateView(View):
    def get(self, request):
        return self.get_context_data()

    def get_context_data(self):
        return {}
""",
        "django/contrib/auth/views.py": VIEWS["django/contrib/auth/views.py"]
        + """

from django.views.generic.base import TemplateView


class PasswordResetDoneView(TemplateView):
    def get_context_data(self):
        return {"done": True}
""",
        "django/contrib/auth/urls.py": VIEWS["django/contrib/auth/urls.py"]
        + "urlpatterns.append(path('done/', views.PasswordResetDoneView.as_view()))\n",
        "django/contrib/admindocs/__init__.py": "",
        "django/contrib/admindocs/views.py": """from django.views.generic.base import TemplateView


class TemplateDetailView(TemplateView):
    def get_context_data(self):
        return {"template": "x"}
""",
    }
    library = {**LIBRARY, **DJANGO, **views, "django/contrib/auth/forms.py": RESET_FORMS}
    urls = (
        "import django.contrib.admindocs.views\nfrom django.urls import include, path\n\n"
        'urlpatterns = [path("accounts/", include("django.contrib.auth.urls"))]\n'
    )
    index = build(tmp_path, library=library, project={**PROJECT, **SHOP, "shop/urls.py": urls})[1]
    edges = registry_edges(index)
    done = "django.contrib.auth.views.PasswordResetDoneView.get_context_data"
    found = find_path(index.scope(done), index, edges)  # type: ignore[arg-type]
    assert found.path is not None, found.rejected
    assert [h.symbol for h in found.path.hops][1:] == [
        "django.views.generic.base.TemplateView.get", done
    ]  # fmt: skip
    other = "django.contrib.admindocs.views.TemplateDetailView.get_context_data"
    assert find_path(index.scope(other), index, edges).path is None  # type: ignore[arg-type]


SERVER = {
    "django/core/__init__.py": "",
    "django/core/wsgi.py": """\
from django.core.handlers.wsgi import WSGIHandler


def get_wsgi_application():
    return WSGIHandler()
""",
    "django/core/handlers/__init__.py": "",
    "django/core/handlers/base.py": "class BaseHandler:\n    def load_middleware(self):\n"
    "        return None\n",
    "django/core/handlers/wsgi.py": """\
from django.core.handlers import base
from django.utils.encoding import repercent_broken_unicode


class WSGIRequest:
    def __init__(self, environ):
        self.path_info = get_path_info(environ)


class WSGIHandler(base.BaseHandler):
    request_class = WSGIRequest

    def __init__(self):
        self.load_middleware()

    def __call__(self, environ, start_response):
        request = self.request_class(environ)
        return request


def get_path_info(environ):
    return repercent_broken_unicode(environ)
""",
    "django/utils/__init__.py": "",
    "django/utils/encoding.py": "def repercent_broken_unicode(path):\n    return path\n",
}
REPERCENT = "django.utils.encoding.repercent_broken_unicode"


def test_the_wsgi_application_routes_every_request_to_its_handler(tmp_path: Path) -> None:
    from vexproof.evidence.paths import find_path
    from vexproof.static.django_routes import server_entry_routes

    wsgi = (
        "import os\n\nfrom django.core.wsgi import get_wsgi_application\n\n"
        "application = get_wsgi_application()\n"
    )
    library = {**LIBRARY, **DJANGO, **SERVER}
    index = build(tmp_path / "a", library=library, project={**PROJECT, "shop/wsgi.py": wsgi})[1]
    (route,) = server_entry_routes(index)
    assert (route.caller, route.line, route.callee, route.rule) == (
        "shop.wsgi",
        5,
        "django.core.handlers.wsgi.WSGIHandler.__call__",
        "django_server_entry",
    )
    assert route.view == "django.core.handlers.wsgi.WSGIHandler"  # exactly: no subclass runs
    found = find_path(index.scope(REPERCENT), index, registry_edges(index))  # type: ignore[arg-type]
    assert found.path is not None, found.rejected
    hops = [(h.symbol, h.via, h.certain) for h in found.path.hops]
    assert all(certain for _, _, certain in hops), hops
    assert ("django.core.handlers.wsgi.WSGIHandler.__call__", "django_server_entry", True) in hops
    assert hops[-1][0] == REPERCENT
    # no application built in project code: no route, and the request path is not reached
    index = build(tmp_path / "b", library=library, project=PROJECT)[1]
    assert server_entry_routes(index) == []
