Useful facts: Django validates uploaded images in `django.forms.fields.ImageField.to_python`,
which calls `PIL.Image.open`; Django calls every class listed in `settings.MIDDLEWARE` for each
request; the Django admin builds model forms for registered models and serves a login page
(`django.contrib.admin.sites.AdminSite.login`); the admin add and change pages validate the model
form through `django.contrib.admin.options.ModelAdmin._changeform_view` -> `form.is_valid()` ->
`django.forms.forms.BaseForm._clean_fields` -> `field.clean()`; a class-based view's
`View.dispatch` calls the method named after the HTTP verb (`get`, `post`).
