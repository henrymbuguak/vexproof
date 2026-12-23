from __future__ import annotations

from pathlib import Path

from tests.codebase import LIBRARY, build
from vexproof.evidence.paths import Step, VerifiedPath, find_path, registry_edges, verify_path
from vexproof.static.django_files import RULE, file_save_routes

FILES = {
    "django/__init__.py": "",
    "django/db/__init__.py": "",
    "django/db/models/__init__.py": "from django.db.models.base import Model\n"
    "from django.db.models.fields.files import FileField, ImageField\n",
    "django/db/models/base.py": """\
class Model:
    def save(self):
        self.save_base()

    def save_base(self):
        self._save_table()

    def _save_table(self):
        values = [f.pre_save(self, False) for f in self._meta.fields]
        return values
""",
    "django/db/models/fields/__init__.py": "",
    "django/db/models/fields/files.py": """\
from django.core.files.storage import default_storage


class FieldFile:
    def __init__(self, field):
        self.storage = field.storage

    def save(self, name, content):
        self.name = self.storage.save(name, content)


class ImageFieldFile(FieldFile):
    pass


class FileField:
    attr_class = FieldFile

    def __init__(self, storage=None):
        self.storage = storage or default_storage

    def pre_save(self, model_instance, add):
        file = getattr(model_instance, self.attname)
        file.save(file.name, file.file)
        return file


class ImageField(FileField):
    attr_class = ImageFieldFile
""",
    "django/core/__init__.py": "",
    "django/core/files/__init__.py": "",
    "django/core/files/storage.py": """\
class Storage:
    def save(self, name, content):
        return self._save(name, content)


class FileSystemStorage(Storage):
    def _save(self, name, content):
        return name


default_storage = FileSystemStorage()
""",
    "django/forms/__init__.py": "from django.forms.models import ModelForm\n",
    "django/forms/models.py": """\
class BaseModelForm:
    def save(self):
        self.instance.save()
        return self.instance


class ModelForm(BaseModelForm):
    pass
""",
    "django/contrib/__init__.py": "",
    "django/contrib/admin/__init__.py": "from django.contrib.admin.sites import site\n"
    "from django.contrib.admin import options\n",
    "django/contrib/admin/options.py": "class ModelAdmin:\n    pass\n",
    "django/contrib/admin/sites.py": """\
class AdminSite:
    def register(self, model, admin_class=None):
        return model

    @property
    def urls(self):
        return []


site = AdminSite()
""",
}
MODELS = """\
from django.db import models


class Item(models.Model):
    image = models.ImageField()


class Order(models.Model):
    pass
"""
ADMIN = """\
from django.contrib import admin
from shop.models import Item, Order

admin.site.register(Item)
admin.site.register(Order)
"""
URLS = "from django.contrib import admin\n\nurlpatterns = [admin.site.urls]\n"
FORMS = """\
from django import forms
from shop.models import Item, Order


class ItemForm(forms.ModelForm):
    class Meta:
        model = Item


class OrderForm(forms.ModelForm):
    class Meta:
        model = Order


def edit(form):
    return form.save()


def edit_order():
    form = OrderForm()
    return form.save()
"""
BASE = {"shop/__init__.py": "", "shop/models.py": MODELS}
STORAGE_SAVE = "django.core.files.storage.Storage.save"
FS_SAVE = "django.core.files.storage.FileSystemStorage._save"
TABLE = "django.db.models.base.Model._save_table"
PRE_SAVE = "django.db.models.fields.files.FileField.pre_save"


def _index(tmp_path: Path, project: dict[str, str]):  # type: ignore[no-untyped-def]
    return build(tmp_path, library={**LIBRARY, **FILES}, project={**BASE, **project})[1]


def test_the_admin_saves_a_registered_model_with_a_file_field(tmp_path: Path) -> None:
    index = _index(tmp_path, {"shop/admin.py": ADMIN, "shop/urls.py": URLS})
    entries, steps = file_save_routes(index)
    assert [(r.caller, r.line, r.callee, r.view) for r in entries] == [
        ("shop.admin", 4, "django.db.models.base.Model.save", "shop.models.Item")
    ]  # Order has no file field
    assert {(s.caller, s.callee) for s in steps} >= {
        (TABLE, PRE_SAVE),
        (PRE_SAVE, "django.db.models.fields.files.FieldFile.save"),
        ("django.db.models.fields.files.FieldFile.save", STORAGE_SAVE),
    }
    found = find_path(index.scope(FS_SAVE), index, registry_edges(index))
    assert found.path is not None, found.rejected
    hops = [(h.symbol, h.via, h.certain) for h in found.path.hops]
    assert all(certain for _, _, certain in hops), hops
    assert hops[0][0] == "shop.admin"
    assert hops[1][1] == RULE
    assert [h for h, _, _ in hops][-3:] == [
        "django.db.models.fields.files.FieldFile.save",
        STORAGE_SAVE,
        FS_SAVE,
    ]


def test_a_model_form_saves_its_model_only_when_self_is_that_form(tmp_path: Path) -> None:
    index = _index(tmp_path, {"shop/forms.py": FORMS})
    entries, steps = file_save_routes(index)
    assert entries == []  # no admin
    (form,) = [s for s in steps if s.caller == "django.forms.models.BaseModelForm.save"]
    assert (form.line, form.callee) == (3, "django.db.models.base.Model.save")
    assert form.caller_self == frozenset({"shop.forms.ItemForm"})
    registry_edges(index)  # registers the framework routes
    walk = [
        Step("shop.forms.edit", 16),
        Step("django.forms.models.BaseModelForm.save", 3),
        Step("django.db.models.base.Model.save", 3),
        Step("django.db.models.base.Model.save_base", 6),
        Step(TABLE, 9),
        Step(PRE_SAVE, 24),
        Step("django.db.models.fields.files.FieldFile.save", 9),
        Step(STORAGE_SAVE, 2),
    ]
    path = verify_path(walk, STORAGE_SAVE, index)
    assert isinstance(path, VerifiedPath), path
    # form.save() and self.instance.save() are possible: the form's class is unknown here;
    # from Model.save on, self is an Item, and every step holds
    assert [h.certain for h in path.hops] == [True, False, False, True, True, True, True, True]
    # an OrderForm saves an Order, which has no file field
    order = [Step("shop.forms.edit_order", 21), *walk[1:]]
    rejected = verify_path(order, STORAGE_SAVE, index)
    assert not isinstance(rejected, VerifiedPath)
    assert any("holds only when self is a ItemForm" in r for r in rejected.reasons), rejected


def test_no_file_save_route_without_a_file_field(tmp_path: Path) -> None:
    models = "from django.db import models\n\n\nclass Order(models.Model):\n    pass\n"
    project = {
        "shop/models.py": models,
        "shop/admin.py": ADMIN.replace("Item, ", "").replace("admin.site.register(Item)\n", ""),
        "shop/urls.py": URLS,
    }
    index = _index(tmp_path, project)
    assert file_save_routes(index) == ([], [])


def test_the_rule_says_what_file_is_so_no_other_save_is_reached(tmp_path: Path) -> None:
    index = _index(tmp_path, {"shop/admin.py": ADMIN, "shop/urls.py": URLS, "shop/forms.py": FORMS})
    registry_edges(index)
    form_save = index.scope("django.forms.models.BaseModelForm.save")
    assert form_save is not None
    # `file.save(...)` in FileField.pre_save matches BaseModelForm.save by name only
    assert PRE_SAVE not in {scope.qualname for scope, _, _ in index.callers(form_save)}
    path = verify_path(
        [
            Step("shop.admin", 4),
            Step("django.db.models.base.Model.save", 3),
            Step("django.db.models.base.Model.save_base", 6),
            Step(TABLE, 9),
            Step(PRE_SAVE, 24),
            Step("django.forms.models.BaseModelForm.save", 2),
        ],
        "django.forms.models.BaseModelForm.save",
        index,
    )
    assert not isinstance(path, VerifiedPath)
    assert any("the receiver is the field's file" in r for r in path.reasons), path
