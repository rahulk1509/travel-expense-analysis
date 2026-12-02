"""Repair the "M@" grade, which was typed with Shift+2 instead of "M2"."""

from django.db import migrations


def fix_grade_typo(apps, schema_editor):
    Employee = apps.get_model("expense", "Employee")
    # "M@" can never match a PolicyLimit row, so every bill belonging to
    # this employee would skip the policy check with no error at all.
    Employee.objects.filter(grade="M@").update(grade="M2")


class Migration(migrations.Migration):

    dependencies = [
        ("expense", "0003_flag_policylimit"),
    ]

    operations = [
        # Not reversible: once updated there is no way to tell which "M2"
        # rows were originally "M@", so rolling back does nothing.
        migrations.RunPython(fix_grade_typo, migrations.RunPython.noop),
    ]
