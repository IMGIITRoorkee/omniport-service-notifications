"""
Tests for registering phones and browsers and copying them out of Redis

Run from the repository folder, in an environment with Django and
firebase_admin 6.2 or later installed, with
    python -m unittest discover --start-directory tests
"""

import importlib
import unittest

import django.apps
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import post_delete

import stubs
from stubs import Category, PushDevice, copy_push_devices, devices
from notifications.utils.push_devices import (
    register_device,
    unregister_device,
)


class RegisterTestCase(unittest.TestCase):
    """
    Registering keeps one row for each installation and for each token
    """

    def setUp(self):
        stubs.reset()
        stubs.Roots.rows = [Category('noticeboard')]
        register_device(1, 'install', 'token')

    def test_registering_again_only_updates_when_it_was_seen(self):
        before = PushDevice.objects.get()

        register_device(1, 'install', 'token')

        after = PushDevice.objects.get()
        self.assertEqual(after.pk, before.pk)
        self.assertGreater(after.datetime_modified, before.datetime_modified)

    def test_a_refreshed_token_replaces_the_old_one(self):
        register_device(1, 'install', 'new')

        self.assertEqual(devices(1), {'install': 'new'})

    def test_a_phone_that_changed_hands_leaves_the_previous_person(self):
        register_device(2, 'other-install', 'token')

        self.assertEqual(devices(1), {})
        self.assertEqual(devices(2), {'other-install': 'token'})

    def test_an_updated_app_replaces_its_old_registration(self):
        register_device(1, 'new-install', 'token', app='noticeboard')
        unregister_device(1, 'install')

        self.assertEqual(devices(1), {'new-install': 'token'})
        self.assertEqual(PushDevice.objects.get().app, 'noticeboard')

    def test_values_that_cannot_be_stored_are_refused(self):
        for values in (
                {'token': ''},
                {'token': 'a' * 1025},
                {'client_identifier': ''},
                {'app': 'no_such_app'},
        ):
            with self.subTest(values), self.assertRaises(ValidationError):
                register_device(**{
                    'person_id': 2, 'client_identifier': 'install',
                    'token': 'token', **values,
                })
        self.assertEqual(devices(1), {'install': 'token'})

    def test_unregistering_leaves_the_other_devices(self):
        register_device(1, 'other-install', 'other')

        unregister_device(1, 'install')

        self.assertEqual(devices(1), {'other-install': 'other'})


class LogoutTestCase(unittest.TestCase):
    """
    A browser registers under the key of its session
    """

    class SessionMap(models.Model):
        session_key = models.CharField(max_length=32)

        class Meta:
            app_label = 'session_auth'

    def test_only_the_browser_that_logs_out_is_forgotten(self):
        stubs.reset()
        register_device(1, 'session', 'browser')
        register_device(1, 'install', 'phone')

        importlib.import_module('notifications.signals')
        post_delete.send(
            sender=self.SessionMap,
            instance=self.SessionMap(session_key='session'),
        )

        self.assertEqual(devices(1), {'install': 'phone'})


class CopyTestCase(unittest.TestCase):
    """
    The devices that Redis holds are copied once, to the right people
    """

    def setUp(self):
        stubs.reset()

    @staticmethod
    def store(person_id, field, token, owned=True):
        stubs.redis.hset(
            f'notifications:push_endpoint:person:{person_id}', field, token
        )
        if owned:
            stubs.redis.set(
                f'notifications:push_endpoint:token:{token}',
                f'{person_id}|{field}',
            )

    @staticmethod
    def copy():
        copy_push_devices.copy_devices(django.apps.apps, None)

    def test_the_devices_of_everyone_are_copied(self):
        self.store(1, 'a', 'first')
        self.store(1, 'b', 'second', owned=False)
        self.store(2, 'c', 'third')

        self.copy()
        self.copy()

        self.assertEqual(devices(1), {'a': 'first', 'b': 'second'})
        self.assertEqual(devices(2), {'c': 'third'})

    def test_a_shared_token_goes_to_its_recorded_owner(self):
        self.store(1, 'a', 'shared', owned=False)
        self.store(2, 'b', 'shared')

        self.copy()

        self.assertEqual((devices(1), devices(2)), ({}, {'b': 'shared'}))

    def test_a_shared_token_without_an_owner_goes_to_nobody(self):
        self.store(1, 'a', 'shared', owned=False)
        self.store(2, 'b', 'shared', owned=False)

        self.copy()

        self.assertFalse(PushDevice.objects.exists())

    def test_a_deleted_person_is_left_out(self):
        self.store(99, 'a', 'token')

        self.copy()

        self.assertFalse(PushDevice.objects.exists())


if __name__ == '__main__':
    unittest.main()
