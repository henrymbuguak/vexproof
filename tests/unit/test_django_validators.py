from __future__ import annotations

from pathlib import Path

from tests.codebase import LIBRARY, PROJECT, build
from vexproof.evidence.paths import Step, VerifiedPath, find_path, registry_edges, verify_path
from vexproof.static.codeindex import CodeIndex
from vexproof.static.django_validators import validator_routes

FORMS = {
    "django/__init__.py": "",
    "django/core/__init__.py": "",
    "django/core/validators.py": """\
class EmailValidator:
    def __call__(self, value):
        return self.validate_domain_part(value)

    def validate_domain_part(self, part):
        return validate_ipv46_address(part)


class URLValidator:
    def __call__(self, value):
        return value


def validate_ipv46_address(value):
    return validate_ipv4_address(value)


def validate_ipv4_address(value):
    return value


validate_email = EmailValidator()
""",
    "django/forms/__init__.py": "from django.forms.fields import CharField, EmailField, URLField\n",
    "django/forms/fields.py": """\
from django.core import validators


class Field:
    default_validators = []

    def clean(self, value):
        self.run_validators(value)
        return value

    def run_validators(self, value):
        for v in self.validators:
            v(value)


class CharField(Field):
    pass


class EmailField(CharField):
    default_validators = [validators.validate_email]


class URLField(CharField):
    default_validators = [validators.URLValidator()]
""",
}
EMAIL = """\
from django import forms


def check(value):
    field = forms.EmailField()
    return field.clean(value)


def name(value):
    field = forms.CharField()
    return field.clean(value)


def any_field(field, value):
    return field.clean(value)
"""
IPV4 = "django.core.validators.validate_ipv4_address"
EMAIL_CALL = "django.core.validators.EmailValidator.__call__"
RUN = "django.forms.fields.Field.run_validators"


def _index(tmp_path: Path, project: dict[str, str]) -> CodeIndex:
    return build(tmp_path, library={**LIBRARY, **FORMS}, project={**PROJECT, **project})[1]


def test_a_built_field_class_routes_run_validators_to_its_default_validators(
    tmp_path: Path,
) -> None:
    index = _index(tmp_path, {"shop/check.py": EMAIL})
    (route,) = validator_routes(index)  # no URLField is built, so no URLValidator route
    assert (route.caller, route.line, route.callee) == (RUN, 13, EMAIL_CALL)
    assert route.fields == {"django.forms.fields.EmailField"}
    found = find_path(index.scope(IPV4), index, registry_edges(index))  # type: ignore[arg-type]
    assert isinstance(found.path, VerifiedPath), found.rejected
    hops = [(h.symbol, h.via, h.certain) for h in found.path.hops]
    assert hops[0][0] == "shop.check.check"
    assert (EMAIL_CALL, "django_field_validators", True) in hops  # self is an EmailField
    assert all(certain for _, _, certain in hops), hops


def test_the_validator_route_needs_self_to_be_one_of_its_fields(tmp_path: Path) -> None:
    index = _index(tmp_path, {"shop/check.py": EMAIL})
    registry_edges(index)
    clean = "django.forms.fields.Field.clean"
    through_char = [
        Step("shop.check.name", 11),
        Step(clean, 8),
        Step(RUN, 13),
        Step(EMAIL_CALL, 2),
    ]
    rejected = verify_path(through_char, EMAIL_CALL, index)
    assert not isinstance(rejected, VerifiedPath)
    assert any("only when self is a EmailField" in r for r in rejected.reasons), rejected
    # where the path does not show the field's class, the hop is possible: a reviewer decides
    unknown = [Step("shop.check.any_field", 15), Step(clean, 8), Step(RUN, 13), Step(EMAIL_CALL, 2)]
    found = verify_path(unknown, EMAIL_CALL, index)
    assert isinstance(found, VerifiedPath), found
    # the start, field.clean on an unknown field, self.run_validators, then the validator
    assert [h.certain for h in found.hops] == [True, False, True, False]


def test_no_route_when_no_loaded_code_builds_the_field(tmp_path: Path) -> None:
    index = _index(tmp_path, {"shop/check.py": "from django import forms\n"})
    assert validator_routes(index) == []
