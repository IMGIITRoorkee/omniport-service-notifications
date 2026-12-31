"""
Tests that the migrations describe the models

Run from the repository folder, in an environment with Django and
firebase_admin 6.2 or later installed, with
    python -m unittest discover --start-directory tests
"""

import io
import unittest

from django.core.management import call_command

import stubs


class MigrationsTestCase(unittest.TestCase):
    """
    A model changed without a migration breaks the site on its next deploy
    """

    def test_no_migration_is_missing(self):
        output = io.StringIO()
        try:
            call_command(
                'makemigrations', 'notifications', check_changes=True,
                dry_run=True, interactive=False, stdout=output, stderr=output,
            )
        except SystemExit:
            self.fail(output.getvalue())


if __name__ == '__main__':
    unittest.main()
