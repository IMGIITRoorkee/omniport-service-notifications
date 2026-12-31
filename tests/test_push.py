"""
Tests for what a push carries and for the tokens it finds dead

Run from the repository folder, in an environment with Django and
firebase_admin 6.2 or later installed, with
    python -m unittest discover --start-directory tests
"""

import email.message
import email.utils
import io
import time
import types
import unittest
from unittest import mock

import firebase_admin
import urllib3
from firebase_admin import credentials, exceptions, messaging

import stubs
from stubs import (
    Category, PushDevice, actions, devices, fcm, prune, serializers, tasks
)

DATA = {
    'type': 'results',
    'profileId': '',
    'season': 'pla',
    'title': 'Results · Placement',
    'notificationId': '7',
}


def batch_response(dead):
    """
    Answer a multicast send with the given exception for each token in
    `dead`, and success for the rest, in the order of the message's tokens
    """

    def send_each_for_multicast(message, dry_run=False):
        return messaging.BatchResponse([
            messaging.SendResponse(
                None if token in dead else {'name': f'messages/{token}'},
                dead.get(token),
            )
            for token in message.tokens
        ])
    return send_each_for_multicast


def unregistered():
    return messaging.UnregisteredError('Requested entity was not found.')


def store(person_id, client_identifier, token, app=''):
    PushDevice.objects.create(
        person_id=person_id, client_identifier=client_identifier,
        token=token, app=app,
    )


class PayloadTestCase(unittest.TestCase):
    """
    The data map and its title reach the message
    """

    def setUp(self):
        stubs.reset()
        self.category = Category(
            'placement_and_internship__results__pla', name='Results'
        )

    def multicast_message(self, data):
        stubs.notification(7, data=data, category=self.category)
        with mock.patch.object(
                messaging, 'send_each_for_multicast', side_effect=batch_response({})
        ) as send_each_for_multicast:
            self.assertIsNotNone(fcm.fcm_push_multicast(7, ['a', 'b']))
        return send_each_for_multicast.call_args.args[0]

    def test_the_multicast_message_carries_the_data_map(self):
        message = self.multicast_message(DATA)

        self.assertEqual(message.data, DATA)
        self.assertEqual(message.tokens, ['a', 'b'])

    def test_the_title_comes_from_the_data_map(self):
        message = self.multicast_message(DATA)

        self.assertEqual(message.notification.title, DATA['title'])

    def test_the_title_falls_back_to_the_category_name(self):
        message = self.multicast_message(None)

        self.assertEqual(message.notification.title, 'Results')
        self.assertEqual(message.data, {})

    def test_every_value_is_sent_as_a_string(self):
        message = self.multicast_message({'profileId': 4900, 'season': None})

        self.assertEqual(message.data, {'profileId': '4900', 'season': ''})

    def test_an_empty_click_action_is_not_sent(self):
        message = self.multicast_message(DATA)

        self.assertIsNone(message.android.notification.click_action)

    def test_ios_plays_the_default_sound(self):
        message = self.multicast_message(DATA)

        self.assertEqual(message.apns.payload.aps.sound, 'default')

    def test_a_failed_send_is_reported(self):
        stubs.notification(7, data=DATA)
        with mock.patch.object(
                messaging, 'send_each_for_multicast',
                side_effect=ValueError('Invalid message')
        ):
            self.assertIsNone(fcm.fcm_push_multicast(7, ['a']))


class SaveTestCase(unittest.TestCase):
    """
    A notification with a data map records its own id in it
    """

    @staticmethod
    def notification(data):
        notification = types.SimpleNamespace(id=None, data=data)

        def save(**kwargs):
            notification.id = 5
        notification.save = mock.Mock(side_effect=save)
        return notification

    def test_the_id_is_added_to_the_data_map(self):
        notification = self.notification({'type': 'results'})

        actions._save(notification)

        self.assertEqual(
            notification.data, {'type': 'results', 'notificationId': '5'}
        )
        notification.save.assert_called_with(update_fields=['data'])

    def test_a_notification_without_a_data_map_is_saved_once(self):
        notification = self.notification(None)

        actions._save(notification)

        self.assertIsNone(notification.data)
        notification.save.assert_called_once_with()


class FollowersTestCase(unittest.TestCase):
    """
    A notification without explicit people reaches those who follow its
    category, sent to their phones like any other
    """

    def test_only_the_followers_are_sent_to(self):
        stubs.reset()
        category = Category('events__sports')
        stubs.followers[category.slug] = ['1', '2']
        store(1, 'a', 'first')
        store(2, 'b', 'second')
        store(3, 'c', 'stranger')
        saved = stubs.notification(7, category=category)
        saved.save = mock.Mock()

        with mock.patch.object(
                actions, 'Notification', return_value=saved
        ), mock.patch.object(
                messaging, 'send_each_for_multicast',
                side_effect=batch_response({})
        ) as send_each_for_multicast:
            actions.push_notification(template='Body', category=category)

        self.assertEqual(
            send_each_for_multicast.call_args.args[0].tokens,
            ['first', 'second'],
        )
        self.assertEqual(
            [key for key in stubs.redis.data if key.endswith(':unread')],
            ['notifications:user_notification:person:1:unread',
             'notifications:user_notification:person:2:unread'],
        )


class DirectSendTestCase(unittest.TestCase):
    """
    A direct send deletes the tokens that will never receive a push again
    """

    def setUp(self):
        stubs.reset()
        stubs.notification(7, data=DATA)
        store(1, 'placement-app:a', 'dead')
        store(1, 'placement-app:b', 'alive')
        store(2, 'placement-app:c', 'elsewhere')
        store(3, 'placement-app:d', 'untouched')

    def send(self, dead, persons=(1, 2)):
        with mock.patch.object(
                messaging, 'send_each_for_multicast', side_effect=batch_response(dead)
        ) as send_each_for_multicast:
            tasks.execute_users_set_push(stubs.notification(7), list(persons))
        return send_each_for_multicast

    def test_only_the_given_people_are_sent_to(self):
        send_each_for_multicast = self.send({})

        tokens = [
            token
            for call in send_each_for_multicast.call_args_list
            for token in call.args[0].tokens
        ]
        self.assertEqual(sorted(tokens), ['alive', 'dead', 'elsewhere'])

    def test_an_unregistered_token_is_removed(self):
        self.send({'dead': unregistered()})

        self.assertEqual(
            devices(1), {'placement-app:b': 'alive'}
        )

    def test_a_token_of_another_sender_is_removed(self):
        self.send({
            'elsewhere': messaging.SenderIdMismatchError('Mismatched sender')
        })

        self.assertEqual(devices(2), {})

    def test_a_token_is_kept_on_any_other_error(self):
        self.send({
            'dead': exceptions.InvalidArgumentError('Invalid message'),
            'alive': exceptions.UnavailableError('Try again later'),
        })

        self.assertEqual(sorted(devices(1).values()), ['alive', 'dead'])

    def test_only_the_tokens_that_failed_for_now_are_sent_to_again(self):
        for error in (
                messaging.QuotaExceededError('Too many messages'),
                exceptions.UnavailableError('Try again later'),
                exceptions.InternalError('Try again later'),
        ):
            with self.subTest(type(error).__name__):
                stubs.retries.clear()
                self.send({
                    'alive': error,
                    'dead': exceptions.InvalidArgumentError('Invalid'),
                })

                self.assertEqual(
                    stubs.retries, [(7, ['alive'])]
                )

    def test_a_batch_waits_for_the_longest_delay_in_it(self):
        self.send({
            'dead': messaging.QuotaExceededError('Too many messages'),
            'alive': exceptions.UnavailableError('Try again later'),
        })

        self.assertEqual(stubs.retries, [(7, ['dead', 'alive'])])
        self.assertGreaterEqual(stubs.waits[-1], 60)

    def test_every_token_is_sent_to_again_when_the_call_fails(self):
        with mock.patch.object(
                messaging, 'send_each_for_multicast',
                side_effect=exceptions.UnknownError('No access token'),
        ):
            tasks.execute_users_set_push(stubs.notification(7), [2])

        self.assertEqual(
            stubs.retries, [(7, ['elsewhere'])]
        )

    def test_a_sent_push_is_not_sent_again(self):
        self.send({'dead': unregistered()})

        self.assertEqual(stubs.retries, [])

    def test_failures_are_logged_without_the_tokens(self):
        with self.assertLogs('notifications', 'WARNING') as logs:
            self.send({
                'alive': messaging.ThirdPartyAuthError('Bad APNs key'),
                'elsewhere': exceptions.UnavailableError('Try again later'),
            })

        self.assertEqual(logs.records[0].getMessage(), (
            'Notification #7 did not reach 2 of 3 tokens: '
            'ThirdPartyAuthError 1, UnavailableError 1'
        ))

    def test_a_token_replaced_since_the_send_is_kept(self):
        PushDevice.objects.filter(token='dead').update(token='newer')

        with mock.patch.object(
                messaging, 'send_each_for_multicast',
                side_effect=batch_response({'dead': unregistered()})
        ):
            tasks.push_to_tokens(7, ['dead'])

        self.assertEqual(devices(1)['placement-app:a'], 'newer')

    def test_tasks_queued_by_the_previous_version_are_still_sent(self):
        with mock.patch.object(
                messaging, 'send_each_for_multicast',
                side_effect=batch_response({'dead': unregistered()})
        ) as send_each_for_multicast:
            tasks.subset_push(7, [
                [1, 'placement-app:a', 'dead'], [2, 'placement-app:c', 'elsewhere']
            ])

        self.assertEqual(
            send_each_for_multicast.call_args.args[0].tokens,
            ['dead', 'elsewhere'],
        )
        self.assertEqual(list(devices(1).values()), ['alive'])

    def test_an_app_gets_only_its_own_notifications(self):
        store(4, 'a', 'browser')
        store(4, 'b', 'placement', app='placement_and_internship')
        store(4, 'c', 'noticeboard', app='noticeboard')

        send_each_for_multicast = self.send({}, persons=[4])

        self.assertEqual(
            send_each_for_multicast.call_args.args[0].tokens,
            ['browser', 'placement'],
        )

    def counts(self):
        row = stubs.Notifications.rows[7]
        return row.devices_targeted, row.devices_sent

    def test_the_targeted_and_sent_devices_are_counted(self):
        self.send({
            'dead': unregistered(),
            'alive': exceptions.UnavailableError('Try again later'),
        })
        self.assertEqual(self.counts(), (3, 1))

        with mock.patch.object(
                messaging, 'send_each_for_multicast',
                side_effect=batch_response({})
        ):
            tasks.subset_push(7, *stubs.retries[0][1:])
        self.assertEqual(self.counts(), (3, 2))

    def test_a_failed_cleanup_does_not_send_again(self):
        with mock.patch.object(
                PushDevice.objects, 'filter', side_effect=RuntimeError
        ), mock.patch.object(
                messaging, 'send_each_for_multicast',
                side_effect=batch_response({'dead': unregistered()})
        ):
            self.assertEqual(tasks.push_to_tokens(7, ['dead']), ([], 0))

    def test_a_personal_notification_removes_dead_tokens_too(self):
        notification = stubs.notification(7)
        notification.save = mock.Mock()
        with mock.patch.object(
                actions, 'Notification', return_value=notification
        ), mock.patch.object(
                messaging, 'send_each_for_multicast',
                side_effect=batch_response({'dead': unregistered()})
        ) as send_each_for_multicast:
            actions.push_notification(
                template='Body',
                category=Category('placement_and_internship__credits_audit'),
                is_personalised=True,
                person=1,
            )

        self.assertEqual(
            sorted(send_each_for_multicast.call_args.args[0].tokens), ['alive', 'dead']
        )
        self.assertEqual(list(devices(1).values()), ['alive'])

    def test_a_personal_notification_that_failed_is_queued(self):
        notification = stubs.notification(7)
        notification.save = mock.Mock()
        busy = batch_response({
            'elsewhere': exceptions.UnavailableError('Try again later')
        })
        with mock.patch.object(
                actions, 'Notification', return_value=notification
        ), mock.patch.object(
                messaging, 'send_each_for_multicast', side_effect=busy
        ) as send_each_for_multicast:
            actions.push_notification(
                template='Body',
                category=Category('placement_and_internship__credits_audit'),
                is_personalised=True,
                person=2,
            )

        self.assertEqual(send_each_for_multicast.call_count, 2)
        self.assertEqual(
            stubs.retries, [(7, ['elsewhere'])]
        )
        self.assertGreaterEqual(stubs.waits[0], 10)


class RetryTestCase(unittest.TestCase):
    """
    A push that failed for now is sent again when FCM wants it, with the real
    library reading the answers of FCM
    """

    def setUp(self):
        stubs.reset()
        stubs.notification(7)
        app = firebase_admin.initialize_app(
            mock.Mock(spec=credentials.Base), {'projectId': 'project'}
        )
        self.addCleanup(firebase_admin.delete_app, app)

    def push(self, status, retry_after=None):
        """
        Push while FCM answers everything with the given status, and return
        the seconds until the push is sent again, or None if it never is
        """

        def answer(*args, **kwargs):
            headers = {'Retry-After': retry_after} if retry_after else {}
            # urllib3 1 reads the headers from msg, and urllib3 2 from headers
            msg = email.message.Message()
            for name, value in headers.items():
                msg[name] = value
            return urllib3.HTTPResponse(
                body=io.BytesIO(b'{}'), headers=headers, msg=msg,
                status=status, preload_content=False,
            )

        stubs.waits.clear()
        with mock.patch.object(
                urllib3.HTTPConnectionPool, '_make_request', side_effect=answer
        ) as self.requests, mock.patch.object(time, 'sleep'):
            try:
                tasks.subset_push(7, ['token'])
            except stubs.Retry as retry:
                self.assertEqual(retry.args, (7, ['token']))
        return stubs.waits[0] if stubs.waits else None

    def test_fcm_decides_how_long_to_wait(self):
        date = email.utils.formatdate(time.time() + 90, usegmt=True)
        for status, retry_after, least in (
                (429, None, 60),
                (429, '90', 90),
                (429, date, 85),
                (429, '1', 10),
                (429, 'soon', 60),
                (429, '7200', 600),
                (500, None, 10),
                (503, None, 10),
                (503, '45', 45),
        ):
            with self.subTest(status=status, retry_after=retry_after):
                wait = self.push(status, retry_after)

                self.assertGreaterEqual(wait, least)
                self.assertLess(wait, least * 1.4)

    def test_a_push_that_fcm_refuses_is_not_sent_again(self):
        for status in (400, 401, 403, 404):
            with self.subTest(status):
                self.assertIsNone(self.push(status))

    def test_the_library_does_not_send_again_by_itself(self):
        for status, retry_after in ((500, None), (503, '30'), (429, '30')):
            with self.subTest(status):
                self.push(status, retry_after)

                self.assertEqual(self.requests.call_count, 1)

    def test_the_wait_doubles_up_to_ten_minutes(self):
        for retries, least in enumerate((10, 20, 40, 80, 160, 320, 600, 600)):
            with self.subTest(retries):
                stubs.request.retries = retries
                wait = self.push(503)

                self.assertGreaterEqual(wait, least)
                self.assertLess(wait, least * 1.4)

    def test_two_batches_do_not_wait_equally_long(self):
        self.assertNotEqual(self.push(503), self.push(503))

    def test_it_gives_up_after_about_an_hour(self):
        for status in (429, 503):
            with self.subTest(status):
                total = 0
                for retries in range(tasks.subset_push.max_retries):
                    stubs.request.retries = retries
                    total += self.push(status)

                self.assertAlmostEqual(total / 60, 60, delta=10)


class PruneTestCase(unittest.TestCase):
    """
    The weekly prune deletes the tokens that FCM rejects, and only those
    """

    def setUp(self):
        stubs.reset()
        store(1, 'placement-app:a', 'alive')
        store(1, 'web-session', 'uninstalled')
        store(2, 'placement-app:b', 'elsewhere')
        store(2, 'placement-app:c', 'unavailable')

    def run_command(self, dry_run, side_effect=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(
                messaging, 'send_each_for_multicast',
                side_effect=side_effect or batch_response({
                    'uninstalled': unregistered(),
                    'elsewhere': messaging.SenderIdMismatchError('Mismatch'),
                    'unavailable': exceptions.UnavailableError('Try later'),
                }),
        ) as send_each_for_multicast:
            prune.Command(stdout=stdout, stderr=stderr).handle(
                dry_run=dry_run
            )
        self.send_each_for_multicast = send_each_for_multicast
        return stdout.getvalue(), stderr.getvalue()

    def test_a_dry_run_lists_the_tokens_and_deletes_nothing(self):
        output, _ = self.run_command(dry_run=True)

        self.assertIn('the dead token of person 1\n', output)
        self.assertIn('the dead token of person 2\n', output)
        self.assertNotIn('uninstalled', output)
        self.assertIn('Would delete 2 dead tokens out of 4', output)
        self.assertEqual(len(devices(1)), 2)
        self.assertEqual(len(devices(2)), 2)

    def test_the_tokens_fcm_rejects_are_deleted(self):
        output, _ = self.run_command(dry_run=False)

        self.assertEqual(
            devices(1), {'placement-app:a': 'alive'}
        )
        self.assertIn('Deleted 2 dead tokens out of 4', output)

    def test_a_token_is_kept_on_any_other_error(self):
        self.run_command(dry_run=False)

        self.assertEqual(
            devices(2), {'placement-app:c': 'unavailable'}
        )

    def test_the_check_is_a_dry_run_send_to_every_token(self):
        self.run_command(dry_run=False)

        self.assertTrue(self.send_each_for_multicast.call_args.kwargs['dry_run'])
        self.assertEqual(
            sorted(self.send_each_for_multicast.call_args.args[0].tokens),
            ['alive', 'elsewhere', 'unavailable', 'uninstalled'],
        )

    def test_tokens_are_checked_in_batches_of_500(self):
        for i in range(497):
            store(3, f'placement-app:{i}', f'token-{i}')

        self.run_command(dry_run=True)

        self.assertEqual(
            [len(call.args[0].tokens)
             for call in self.send_each_for_multicast.call_args_list],
            [500, 1],
        )

    def test_nothing_is_deleted_when_fcm_cannot_be_reached(self):
        _, errors = self.run_command(
            dry_run=False, side_effect=exceptions.UnavailableError('Down')
        )

        self.assertEqual(len(devices(1)), 2)
        self.assertIn('4 tokens could not be checked with FCM', errors)


class SerializerTestCase(unittest.TestCase):
    """
    The bell's header comes from the title sent with the push
    """

    def setUp(self):
        stubs.reset()

    @staticmethod
    def serialize(data, unread=()):
        notification = stubs.notification(7, data=data, category=Category(
            'placement_and_internship__profile_announcement__pla',
            name='Placement',
        ))
        return serializers.NotificationSerializer(
            notification, context={'unread': set(unread)}
        ).to_representation(notification)

    def test_the_title_replaces_the_category_name(self):
        representation = self.serialize(DATA)

        self.assertEqual(representation['category']['name'], DATA['title'])
        self.assertEqual(
            representation['category']['slug'],
            'placement_and_internship__profile_announcement__pla',
        )

    def test_the_category_name_stays_without_a_title(self):
        for data in (None, {'type': 'results'}, {'title': ''}):
            self.assertEqual(
                self.serialize(data)['category']['name'], 'Placement'
            )

    def test_the_data_map_and_unread_state_are_returned(self):
        representation = self.serialize(DATA, unread=[7])

        self.assertEqual(representation['data'], DATA)
        self.assertTrue(representation['unread'])


if __name__ == '__main__':
    unittest.main()
