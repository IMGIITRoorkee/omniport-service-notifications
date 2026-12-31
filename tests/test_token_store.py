"""
Tests for registering push tokens and forgetting them

Run from the repository folder, in an environment with Django and
firebase_admin 6.2 or later installed, with
    python -m unittest discover --start-directory tests
"""

import unittest

import stubs
from stubs import PushEndpoint, push_endpoints


class RegisterEndpointTestCase(unittest.TestCase):
    """
    Posting a token stores it, and forgets any token it replaces
    """

    def setUp(self):
        stubs.reset()

    def test_a_new_token_is_stored_with_its_owner(self):
        push_endpoints.register_endpoint(1, 'placement-app:a', 'token')

        self.assertEqual(
            PushEndpoint.fetch_one(1, 'placement-app:a'), 'token'
        )
        self.assertEqual(PushEndpoint.owner('token'), (1, 'placement-app:a'))
        self.assertEqual(sorted(stubs.redis.data), [
            'notifications:push_endpoint:person:1',
            'notifications:push_endpoint:token:token',
        ])

    def test_a_reassigned_token_is_taken_from_the_previous_owner(self):
        push_endpoints.register_endpoint(1, 'placement-app:a', 'token')

        push_endpoints.register_endpoint(2, 'placement-app:b', 'token')

        self.assertEqual(PushEndpoint.fetch(1), [])
        self.assertEqual(PushEndpoint.fetch(2), ['token'])
        self.assertEqual(PushEndpoint.owner('token'), (2, 'placement-app:b'))

    def test_a_token_moved_to_another_field_leaves_the_first(self):
        push_endpoints.register_endpoint(1, 'placement-app:a', 'token')

        push_endpoints.register_endpoint(1, 'placement-app:b', 'token')

        self.assertEqual(
            PushEndpoint.fetch_fields(1), {'placement-app:b': 'token'}
        )

    def test_a_refreshed_token_replaces_the_old_one(self):
        push_endpoints.register_endpoint(1, 'placement-app:a', 'old')

        push_endpoints.register_endpoint(1, 'placement-app:a', 'new')

        self.assertEqual(PushEndpoint.fetch(1), ['new'])
        self.assertIsNone(PushEndpoint.owner('old'))


class UnregisterEndpointTestCase(unittest.TestCase):
    """
    Deleting a token forgets it and who owned it
    """

    def setUp(self):
        stubs.reset()
        push_endpoints.register_endpoint(1, 'placement-app:a', 'token')
        push_endpoints.register_endpoint(1, 'placement-app:b', 'other')

    def test_the_token_and_its_keys_are_forgotten(self):
        push_endpoints.unregister_endpoint(1, 'placement-app:a')

        self.assertEqual(
            PushEndpoint.fetch_fields(1), {'placement-app:b': 'other'}
        )
        self.assertIsNone(PushEndpoint.owner('token'))
        self.assertEqual(PushEndpoint.owner('other'), (1, 'placement-app:b'))

    def test_an_unknown_field_changes_nothing(self):
        self.assertTrue(
            push_endpoints.unregister_endpoint(1, 'placement-app:c')
        )
        self.assertEqual(len(PushEndpoint.fetch(1)), 2)


if __name__ == '__main__':
    unittest.main()
