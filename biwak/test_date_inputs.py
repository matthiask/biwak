"""Date and time fields render ISO values, the only format
``<input type="date">`` and ``type="time"`` read, in every language"""

import datetime as dt
import re

from django import forms
from django.test import SimpleTestCase
from django.utils import translation

import biwak.urls  # noqa: F401 (imports every view and its forms)


def _forms(cls=forms.BaseForm):
    """Every form class there is, the app's and Django's"""
    for sub in cls.__subclasses__():
        yield sub
        yield from _forms(sub)


class DateInputTest(SimpleTestCase):
    def test_every_date_and_time_field_renders_iso(self):
        checked = 0
        for form_class in set(_forms()):
            if not form_class.__module__.startswith("biwak."):
                continue
            for name, field in form_class.base_fields.items():
                widget = field.widget
                kind = getattr(widget, "input_type", None)
                if kind == "date":
                    value, expected = dt.date(2020, 2, 7), "2020-02-07"
                elif kind == "time":
                    value, expected = dt.time(9, 5), "09:05"
                else:
                    continue
                checked += 1
                with self.subTest(form=form_class.__name__, field=name):
                    with translation.override("de"):
                        html = widget.render(name, value)
                    self.assertRegex(html, rf'value="{re.escape(expected)}"')
        self.assertGreater(checked, 5)
