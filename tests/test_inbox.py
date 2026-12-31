"""
Tests for the unread state of the notifications in a person's inbox

Run from the repository folder, in an environment with Django and
firebase_admin 6.2 or later installed, with
    python -m unittest discover --start-directory tests
"""

import unittest

import stubs
from notifications.redisdb import UserNotification


class UnreadTestCase(unittest.TestCase):
    """
    A notification is unread until it is marked read, however it was sent
    """

    def setUp(self):
        stubs.reset()
        UserNotification(person_id=1, notification_id=7).push()
        UserNotification.push_multiple(persons=[1], notification_id=8)

    def test_a_personal_and_a_mass_notification_are_unread(self):
        self.assertEqual(
            UserNotification.fetch(1), {'all': {7, 8}, 'unread': {7, 8}}
        )

    def test_a_personal_notification_can_be_marked_read(self):
        self.assertEqual(UserNotification.mark_read(1, [7]), 1)
        self.assertEqual(UserNotification.fetch(1)['unread'], {8})


if __name__ == '__main__':
    unittest.main()
